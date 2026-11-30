from datetime import datetime, timedelta
import json
import os
import time
import pandas as pd
import requests
from google import genai

STORICO_FILE = "storico_meteo.csv"
BASE_API = "https://api.open-meteo.com/v1/forecast"
HEADERS = {"User-Agent": "MeteoMultiZonaApp/2.0"}

LOCALITA = [
    {
        "id": "scandiano",
        "nome": "Scandiano & Zona",
        "icona": "📍",
        "lat": 44.598,
        "lon": 10.695,
        "file": "index.html",
        "ai_loc": "Scandiano (Emilia-Romagna, pedecollina)",
        "ai_focus": "temperature, nebbie o sole, vento, precipitazioni",
        "wc_url": "https://www.reggioemiliameteo.it/webcam-scandiano.php",
        "wc_rete": "ReggioEmiliaMeteo • Scandiano",
        "wc_list": [
            ("Scandiano Centro", "https://www.reggioemiliameteo.it/webcam/scandiano/current.jpg"),
            ("Albinea / Colline", "https://www.reggioemiliameteo.it/webcam/albinea/current.jpg"),
        ],
    },
    {
        "id": "lama_mocogno",
        "nome": "Lama Mocogno",
        "icona": "🏔️",
        "lat": 44.307,
        "lon": 10.731,
        "file": "lama-mocogno.html",
        "ai_loc": "Lama Mocogno (Appennino Modenese, 840 m)",
        "ai_focus": "temperature, gelate, vento, pioggia o neve",
        "wc_url": "https://www.emiliaromagnacams.com/modena/lama-mocogno",
        "wc_rete": "EmiliaRomagnaMeteo • Lama Mocogno",
        "wc_list": [
            ("Lama Mocogno (840 m)", "https://www.emiliaromagnacams.com/webcam/lamamocogno/current.jpg"),
            ("Passo del Lupo / Cimone", "https://www.emiliaromagnacams.com/webcam/passodellupo/current.jpg"),
        ],
    },
]

GIORNI = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]


def scarica_modelli(lat, lon):
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": ["weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_sum"],
        "hourly": ["temperature_2m", "pressure_msl", "geopotential_height_500hPa"],
        "models": ["ecmwf_ifs025", "gfs_seamless", "icon_seamless"],
        "timezone": "Europe/Rome",
        "forecast_days": 5,
    }
    for i in range(4):
        try:
            print(f"Scarico modelli ({lat},{lon}) - tentativo {i+1}/4", flush=True)
            r = requests.get(BASE_API, params=params, headers=HEADERS, timeout=(10, 25))
            r.raise_for_status()
            return r.json()
        except requests.exceptions.RequestException as e:
            print(f"Errore tentativo {i+1}: {e}", flush=True)
            if i == 3:
                raise
            time.sleep(3)


def giorno_str(data_s, idx):
    dt = datetime.strptime(data_s, "%Y-%m-%d")
    b = dt.strftime("%d/%m")
    if idx == 0:
        return f"Oggi <span class='sub'>({b})</span>"
    if idx == 1:
        return f"Domani <span class='sub'>({b})</span>"
    return f"{GIORNI[dt.weekday()]} <span class='sub'>({b})</span>"


def icona_meteo(c):
    if c is None or pd.isna(c):
        return "❓", "Non disp."
    c = int(c)
    if c == 0:
        return "☀️", "Sereno"
    if c in [1, 2]:
        return "⛅", "Poco nuvoloso"
    if c == 3:
        return "☁️", "Nuvoloso"
    if c in [45, 48]:
        return "🌫️", "Nebbia"
    if c in [51, 53, 55, 56, 57]:
        return "🌦️", "Pioviggine"
    if c in [61, 63, 65, 66, 67, 80, 81, 82]:
        return "🌧️", "Pioggia"
    if c in [71, 73, 75, 77, 85, 86]:
        return "❄️", "Neve"
    if c in [95, 96, 99]:
        return "⛈️", "Temporale"
    return "🌤️", "Variabile"


def testo_ai(loc, d, h):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return ""
    righe = []
    for i in range(5):
        s, e = i * 24, (i + 1) * 24
        pg = [x for x in h.get("pressure_msl_gfs_seamless", [])[s:e] if x is not None]
        zg = [x for x in h.get("geopotential_height_500hPa_gfs_seamless", [])[s:e] if x is not None]
        extra = f" | P:{round(sum(pg)/len(pg))}hPa" if pg else ""
        extra += f" Z500:{round(sum(zg)/len(zg))}m" if zg else ""
        righe.append(
            f"- {d['time'][i]}: ECMWF {d['temperature_2m_min_ecmwf_ifs025'][i]}/{d['temperature_2m_max_ecmwf_ifs025'][i]}° "
            f"({d['precipitation_sum_ecmwf_ifs025'][i]}mm), GFS {d['temperature_2m_min_gfs_seamless'][i]}/"
            f"{d['temperature_2m_max_gfs_seamless'][i]}° ({d['precipitation_sum_gfs_seamless'][i]}mm), "
            f"ICON {d['temperature_2m_min_icon_seamless'][i]}/{d['temperature_2m_max_icon_seamless'][i]}°{extra}"
        )
    prompt = (
        f"Sei un meteorologo. Analizza questi dati per {loc['ai_loc']} (5 giorni):\n" + "\n".join(righe) +
        '\nRispondi SOLO con 2 tag <p> HTML (max 110 parole totali, niente markdown):\n'
        '1. <p style="margin:0 0 8px 0;"><strong>Analisi tecnica:</strong> confronto ECMWF, GFS, ICON (pressione, Z500, sinottica).</p>\n'
        f'2. <p style="margin:0;background:#f8fafc;padding:8px;border-radius:8px;"><strong>In parole povere, che tempo farà?</strong> sintesi pratica ({loc["ai_focus"]}).</p>'
    )
    client = genai.Client(api_key=key)
    for _ in range(3):
        try:
            res = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
            txt = res.text.replace("```html", "").replace("```", "").strip()
            ora = datetime.now().strftime("%d/%m %H:%M")
            return f'<div class="card" style="border-left:4px solid #1e3a8a;"><h2>🧭 ANALISI SINOTTICA <span class="muted">Agg. {ora}</span></h2><div class="ai-txt">{txt}</div></div>'
        except Exception as err:
            print(f"AI retry: {err}", flush=True)
            time.sleep(3)
    return ""


def storico_modelli(loc_id, oggi, ieri, d, reale_tmax):
    cols = ["localita", "data_previsione", "target_data", "ecmwf_tmax", "gfs_tmax", "icon_tmax", "reale_tmax"]
    row = {
        "localita": loc_id,
        "data_previsione": oggi,
        "target_data": d["time"][1],
        "ecmwf_tmax": d["temperature_2m_max_ecmwf_ifs025"][1],
        "gfs_tmax": d["temperature_2m_max_gfs_seamless"][1],
        "icon_tmax": d["temperature_2m_max_icon_seamless"][1],
        "reale_tmax": None,
    }
    if os.path.exists(STORICO_FILE):
        df = pd.read_csv(STORICO_FILE)
        if "localita" not in df.columns:
            df["localita"] = "scandiano"
    else:
        df = pd.DataFrame(columns=cols)

    m = (df["localita"] == loc_id) & (df["target_data"] == ieri)
    if m.any():
        df.loc[m, "reale_tmax"] = reale_tmax
    df = df[~((df["localita"] == loc_id) & (df["data_previsione"] == oggi))]
    df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    df.to_csv(STORICO_FILE, index=False)

    v = df[df["localita"] == loc_id].dropna(subset=["reale_tmax"])
    if len(v) == 0:
        return "<p class='muted'>Raccolta dati avviata oggi. Pagella disponibile da domani!</p>"
    ee = (v["ecmwf_tmax"] - v["reale_tmax"]).abs().mean()
    eg = (v["gfs_tmax"] - v["reale_tmax"]).abs().mean()
    ei = (v["icon_tmax"] - v["reale_tmax"]).abs().mean()
    return (
        "<div class='score-grid'>"
        f"<div class='pill'><strong>ECMWF</strong><span>{max(0,round(100-ee*10))}%</span><small>err {ee:.1f}°</small></div>"
        f"<div class='pill'><strong>ICON</strong><span>{max(0,round(100-ei*10))}%</span><small>err {ei:.1f}°</small></div>"
        f"<div class='pill'><strong>GFS</strong><span>{max(0,round(100-eg*10))}%</span><small>err {eg:.1f}°</small></div>"
        "</div>"
    )


def crea_pagina(loc):
    print(f"=== {loc['nome']} ===", flush=True)
    lat, lon = loc["lat"], loc["lon"]
    res = scarica_modelli(lat, lon)
    d, h = res["daily"], res["hourly"]
    ai_html = testo_ai(loc, d, h)

    ieri = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    oggi = datetime.now().strftime("%Y-%m-%d")
    rp = requests.get(
        BASE_API,
        params={"latitude": lat, "longitude": lon, "daily": ["temperature_2m_max", "temperature_2m_min", "precipitation_sum"], "past_days": 2, "forecast_days": 1, "models": "best_match", "timezone": "Europe/Rome"},
        headers=HEADERS,
        timeout=(10, 25),
    ).json()
    idx = rp["daily"]["time"].index(ieri)
    rtmax, rtmin, rrain = rp["daily"]["temperature_2m_max"][idx], rp["daily"]["temperature_2m_min"][idx], rp["daily"]["precipitation_sum"][idx]
    pagella = storico_modelli(loc["id"], oggi, ieri, d, rtmax)

    tmax = [d["temperature_2m_max_ecmwf_ifs025"][0], d["temperature_2m_max_gfs_seamless"][0], d["temperature_2m_max_icon_seamless"][0]]
    tmin = [d["temperature_2m_min_ecmwf_ifs025"][0], d["temperature_2m_min_gfs_seamless"][0], d["temperature_2m_min_icon_seamless"][0]]
    sp = max(tmax) - min(tmax)
    aff_t, aff_c = ("🟢 Alta affidabilità", "rgba(34,197,94,.28)") if sp <= 1.2 else (("🟡 Media affidabilità", "rgba(234,179,8,.32)") if sp <= 2.5 else ("🔴 Bassa affidabilità", "rgba(239,68,68,.32)"))

    giorni_html = ""
    for i in range(5):
        ic, ds = icona_meteo(d["weather_code_ecmwf_ifs025"][i])
        pm = round((d["precipitation_sum_ecmwf_ifs025"][i] + d["precipitation_sum_gfs_seamless"][i] + d["precipitation_sum_icon_seamless"][i]) / 3, 1)
        rb = f"<span class='rp on'>💧 {pm}mm</span>" if pm > 0 else "<span class='rp'>Asciutto</span>"
        giorni_html += (
            f"<div class='drow'><div class='dl'><div class='dic'>{ic}</div><div><b>{giorno_str(d['time'][i],i)}</b><div class='dds'>{ds} • {rb}</div></div></div>"
            f"<div class='dm'>"
            f"<div class='mb'><span>ECMWF</span><b class='c1'>{d['temperature_2m_min_ecmwf_ifs025'][i]}°</b>/<b class='c2'>{d['temperature_2m_max_ecmwf_ifs025'][i]}°</b></div>"
            f"<div class='mb'><span>GFS</span><b class='c1'>{d['temperature_2m_min_gfs_seamless'][i]}°</b>/<b class='c2'>{d['temperature_2m_max_gfs_seamless'][i]}°</b></div>"
            f"<div class='mb'><span>ICON</span><b class='c1'>{d['temperature_2m_min_icon_seamless'][i]}°</b>/<b class='c2'>{d['temperature_2m_max_icon_seamless'][i]}°</b></div>"
            f"</div></div>"
        )

    wc_html = ""
    for nome_w, url_w in loc["wc_list"]:
        wc_html += f"<div class='wcb'><div class='wcl'>{nome_w}</div><a href='{loc['wc_url']}' target='_blank'><img class='wci' data-src='{url_w}' onerror=\"this.style.display='none';this.nextElementSibling.style.display='flex'\"><div class='wcf'>📷 Apri {nome_w} ↗</div></a></div>"

    nav = "<div class='nav'>" + "".join(f"<a href='{x['file']}' class='nt {'act' if x['id']==loc['id'] else ''}'>{x['icona']} {x['nome']}</a>" for x in LOCALITA) + "</div>"
    svg = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 180 180'%3E%3Crect width='180' height='180' rx='40' fill='%231e3a8a'/%3E%3Ccircle cx='70' cy='72' r='30' fill='%23facc15'/%3E%3Cpath d='M125 125H62c-15 0-27-11-27-26 0-13 10-24 23-26 5-16 20-27 37-27 21 0 38 17 38 38 0 2 0 4-1 6 11 3 19 13 19 25 0 14-12 26-26 26z' fill='%23fff'/%3E%3C/svg%3E"

    html = f"""<!DOCTYPE html>
<html lang="it"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="theme-color" content="#1e3a8a">
<link rel="apple-touch-icon" href="{svg}"><title>Meteo {loc['nome']}</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script><script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<style>
*{{box-sizing:border-box}}body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#eef2f6;color:#1e293b;margin:0;padding:10px}}
.c{{max-width:820px;margin:0 auto}}.nav{{display:flex;gap:6px;margin-bottom:8px;background:#dde4ee;padding:3px;border-radius:10px}}
.nt{{flex:1;text-align:center;text-decoration:none;padding:6px;border-radius:8px;font-size:.84rem;font-weight:700;color:#475569}}.nt.act{{background:#fff;color:#1e3a8a;box-shadow:0 1px 4px rgba(0,0,0,.08)}}
.hero{{background:linear-gradient(135deg,#1e3a8a,#3b82f6);color:#fff;border-radius:12px;padding:7px 12px;margin-bottom:10px;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px}}
.hl{{display:flex;align-items:center;gap:8px}}.nic{{font-size:1.5rem}}.ntm{{font-size:1.4rem;font-weight:800}}.hloc{{font-size:.85rem;font-weight:700}}.hsub{{font-size:.68rem;opacity:.9}}
.hr{{text-align:right;font-size:.72rem;line-height:1.3}}.aff{{display:inline-block;background:{aff_c};padding:1px 6px;border-radius:5px;font-weight:600;font-size:.68rem}}
.card,details{{background:#fff;border-radius:14px;padding:13px 15px;margin-bottom:10px;box-shadow:0 2px 6px rgba(0,0,0,.04)}}
details{{padding:0;overflow:hidden}}summary{{list-style:none;padding:12px 15px;font-size:.92rem;font-weight:700;color:#1e3a8a;cursor:pointer;display:flex;justify-content:space-between;align-items:center}}
summary::-webkit-details-marker{{display:none}}.hint{{font-size:.7rem;color:#64748b;background:#f1f5f9;padding:2px 8px;border-radius:99px}}.ab{{padding:12px 15px;border-top:1px solid #f1f5f9}}
h2{{margin:0 0 10px;font-size:.94rem;color:#334155;display:flex;justify-content:space-between;align-items:center}}.muted{{font-size:.72rem;font-weight:400;color:#64748b}}.ai-txt{{font-size:.84rem;line-height:1.45}}
.hs{{display:flex;gap:7px;overflow-x:auto;padding-bottom:4px}}.hc{{min-width:68px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:7px 4px;text-align:center;flex-shrink:0}}
.ht{{font-size:.75rem;font-weight:700;color:#475569}}.hi{{font-size:1.25rem;margin:3px 0}}.htp{{font-size:.95rem;font-weight:800}}.hrn{{font-size:.68rem;color:#0284c7;font-weight:600;min-height:12px}}.hwd{{font-size:.65rem;color:#64748b}}
#rmap{{width:100%;height:270px;border-radius:10px;background:#e2e8f0;z-index:1}}.rctrl{{display:flex;justify-content:space-between;align-items:center;margin:8px 0 14px;background:#f8fafc;padding:6px 10px;border-radius:8px;border:1px solid #e2e8f0}}
.rbtn{{background:#1e3a8a;color:#fff;border:none;border-radius:6px;padding:4px 10px;font-size:.76rem;font-weight:700;cursor:pointer}}
.wcg{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px}}.wcb{{background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden}}
.wcl{{font-size:.75rem;font-weight:700;padding:5px 8px;background:#f1f5f9}}.wci{{width:100%;height:165px;object-fit:cover;display:block}}.wcf{{display:none;height:80px;align-items:center;justify-content:center;background:#eff6ff;color:#1d4ed8;font-weight:700;font-size:.82rem}}
.drow{{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;padding:9px 0;border-bottom:1px solid #f1f5f9}}.drow:last-child{{border:0;padding-bottom:0}}
.dl{{display:flex;align-items:center;gap:8px;min-width:175px}}.dic{{font-size:1.6rem;width:30px;text-align:center}}.sub{{font-weight:400;color:#64748b;font-size:.8rem}}.dds{{font-size:.78rem;color:#475569}}
.rp{{background:#f1f5f9;color:#64748b;padding:1px 5px;border-radius:5px;font-size:.
