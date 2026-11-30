from datetime import datetime, timedeltafrom datetime import datetime, timedelta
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
        "icona_titolo": "📍",
        "lat": 44.598,
        "lon": 10.695,
        "file_html": "index.html",
        "contesto_ai": "Scandiano (Emilia-Romagna, pedecollina)",
        "focus_ai": "temperature, nebbie o sole, vento, precipitazioni",
        "webcam_url": "https://www.reggioemiliameteo.it/webcam-scandiano.php",
        "webcam_rete": "ReggioEmiliaMeteo • Scandiano & Pedecollina",
        "webcam_imgs": [
            {"nome": "Scandiano Centro / Rocca", "img": "https://www.reggioemiliameteo.it/webcam/scandiano/current.jpg"},
            {"nome": "Albinea / Colline Reggiane", "img": "https://www.reggioemiliameteo.it/webcam/albinea/current.jpg"},
        ],
    },
    {
        "id": "lama_mocogno",
        "nome": "Lama Mocogno",
        "icona_titolo": "🏔️",
        "lat": 44.307,
        "lon": 10.731,
        "file_html": "lama-mocogno.html",
        "contesto_ai": "Lama Mocogno (Appennino Modenese, 840 m s.l.m.)",
        "focus_ai": "temperature, gelate, vento di crinale, pioggia o neve",
        "webcam_url": "https://www.emiliaromagnacams.com/modena/lama-mocogno",
        "webcam_rete": "EmiliaRomagnaMeteo • Lama Mocogno & Crinale",
        "webcam_imgs": [
            {"nome": "Lama Mocogno (840 m)", "img": "https://www.emiliaromagnacams.com/webcam/lamamocogno/current.jpg"},
            {"nome": "Passo del Lupo / Cimone", "img": "https://www.emiliaromagnacams.com/webcam/passodellupo/current.jpg"},
        ],
    },
]

GIORNI_SETTIMANA = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]


def scarica_tutti_modelli(lat, lon):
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
            print(f"Scaricamento modelli per ({lat}, {lon}) - tentativo {i + 1}/4...", flush=True)
            r = requests.get(BASE_API, params=params, headers=HEADERS, timeout=(10, 25))
            r.raise_for_status()
            return r.json()
        except requests.exceptions.RequestException as e:
            print(f"Tentativo {i + 1}/4 fallito: {e}", flush=True)
            if i == 3:
                raise
            time.sleep(3)


def formatta_giorno(data_str, indice):
    dt = datetime.strptime(data_str, "%Y-%m-%d")
    nome = GIORNI_SETTIMANA[dt.weekday()]
    data_breve = dt.strftime("%d/%m")
    if indice == 0:
        return f"Oggi <span class='sub-date'>({data_breve})</span>"
    if indice == 1:
        return f"Domani <span class='sub-date'>({data_breve})</span>"
    return f"{nome} <span class='sub-date'>({data_breve})</span>"


def info_meteo(codice):
    if codice is None or pd.isna(codice):
        return "❓", "Non disp."
    c = int(codice)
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


def genera_scheda_sinottica(loc, d, h):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return ""

    righe_dati = []
    for idx in range(5):
        dt_str = d["time"][idx]
        h_start, h_end = idx * 24, (idx + 1) * 24
        p_g = [x for x in h.get("pressure_msl_gfs_seamless", [])[h_start:h_end] if x is not None]
        z_g = [x for x in h.get("geopotential_height_500hPa_gfs_seamless", [])[h_start:h_end] if x is not None]
        press_str = f" | Pressione: {round(sum(p_g)/len(p_g))} hPa" if p_g else ""
        press_str += f" | Z500: {round(sum(z_g)/len(z_g))} m" if z_g else ""

        righe_dati.append(
            f"- {dt_str}: "
            f"ECMWF {d['temperature_2m_min_ecmwf_ifs025'][idx]}°/{d['temperature_2m_max_ecmwf_ifs025'][idx]}° ({d['precipitation_sum_ecmwf_ifs025'][idx]}mm), "
            f"GFS {d['temperature_2m_min_gfs_seamless'][idx]}°/{d['temperature_2m_max_gfs_seamless'][idx]}° ({d['precipitation_sum_gfs_seamless'][idx]}mm), "
            f"ICON {d['temperature_2m_min_icon_seamless'][idx]}°/{d['temperature_2m_max_icon_seamless'][idx]}° ({d['precipitation_sum_icon_seamless'][idx]}mm)"
            f"{press_str}"
        )

    ora_agg = datetime.now().strftime("%d/%m %H:%M")
    prompt = f"""
    Sei un meteorologo esperto. Analizza questi dati ECMWF, GFS e ICON per {loc['contesto_ai']} nei prossimi 5 giorni:
    {chr(10).join(righe_dati)}
    Scrivi due brevi paragrafi HTML senza markdown:
    1. <p style="margin:0 0 8px 0;"><strong>Analisi tecnica:</strong> confronto sintetico tra ECMWF, GFS e ICON (pressione, Z500, anticiclone vs saccature).</p>
    2. <p style="margin:0; background:#f8fafc; padding:8px 10px; border-radius:8px;"><strong>In parole povere, che tempo farà?</strong> traduzione pratica giorno per giorno per {loc['nome']} ({loc['focus_ai']}).</p>
    Massimo 115 parole totali.
    """

    client = genai.Client(api_key=api_key)
    for tentativo in range(3):
        try:
            print(f"Generazione analisi AI per {loc['nome']}...", flush=True)
            response = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
            testo_html = response.text.replace("```html", "").replace("```", "").strip()
            return f'<div class="card" style="border-left: 4px solid #1e3a8a;"><h2>🧭 ANALISI SINOTTICA & TENDENZA <span style="font-size:0.75rem; font-weight:normal; color:#64748b;">Agg. {ora_agg}</span></h2><div style="font-size: 0.85rem; line-height: 1.5; color: #334155;">{testo_html}</div></div>'
        except Exception as e:
            print(f"Tentativo AI {tentativo + 1}/3 fallito: {e}", flush=True)
            time.sleep(3)
    return ""


def aggiorna_storico(loc_id, oggi, ieri, d, reale_tmax):
    colonne = ["localita", "data_previsione", "target_data", "ecmwf_tmax", "gfs_tmax", "icon_tmax", "ecmwf_pioggia", "gfs_pioggia", "icon_pioggia", "reale_tmax"]
    nuova_riga = {
        "localita": loc_id,
        "data_previsione": oggi,
        "target_data": d["time"][1],
        "ecmwf_tmax": d["temperature_2m_max_ecmwf_ifs025"][1],
        "gfs_tmax": d["temperature_2m_max_gfs_seamless"][1],
        "icon_tmax": d["temperature_2m_max_icon_seamless"][1],
        "ecmwf_pioggia": d["precipitation_sum_ecmwf_ifs025"][1],
        "gfs_pioggia": d["precipitation_sum_gfs_seamless"][1],
        "icon_pioggia": d["precipitation_sum_icon_seamless"][1],
        "reale_tmax": None,
    }

    if os.path.exists(STORICO_FILE):
        df_storico = pd.read_csv(STORICO_FILE)
        if "localita" not in df_storico.columns:
            df_storico["localita"] = "scandiano"
    else:
        df_storico = pd.DataFrame(columns=colonne)

    mask_ieri = (df_storico["localita"] == loc_id) & (df_storico["target_data"] == ieri)
    if mask_ieri.any():
        df_storico.loc[mask_ieri, "reale_tmax"] = reale_tmax

    df_storico = df_storico[~((df_storico["localita"] == loc_id) & (df_storico["data_previsione"] == oggi))]
    df_storico = pd.concat([df_storico, pd.DataFrame([nuova_riga])], ignore_index=True)
    df_storico.to_csv(STORICO_FILE, index=False)

    verificati = df_storico[df_storico["localita"] == loc_id].dropna(subset=["reale_tmax"])
    if len(verificati) > 0:
        err_e = (verificati["ecmwf_tmax"] - verificati["reale_tmax"]).abs().mean()
        err_g = (verificati["gfs_tmax"] - verificati["reale_tmax"]).abs().mean()
        err_i = (verificati["icon_tmax"] - verificati["reale_tmax"]).abs().mean()
        return f"<div class='score-grid'><div class='score-pill'><strong>ECMWF</strong><span>{max(0, round(100 - err_e * 10))}%</span><small>err. {err_e:.1f}°C</small></div><div class='score-pill'><strong>ICON</strong><span>{max(0, round(100 - err_i * 10))}%</span><small>err. {err_i:.1f}°C</small></div><div class='score-pill'><strong>GFS</strong><span>{max(0, round(100 - err_g * 10))}%</span><small>err. {err_g:.1f}°C</small></div></div>"
    return "<p style='margin:0; color:#475569;'>Raccolta dati avviata oggi per questa località. La pagella comparirà da domani!</p>"


def genera_pagina(loc):
    print(f"=== Elaborazione {loc['nome']} ===", flush=True)
    lat, lon = loc["lat"], loc["lon"]
    res = scarica_tutti_modelli(lat, lon)
    d, h = res["daily"], res["hourly"]

    scheda_sinottica = genera_scheda_sinottica(loc, d, h)
    ieri = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    oggi = datetime.now().strftime("%Y-%m-%d")

    res_p = requests.get(
        BASE_API,
        params={"latitude": lat, "longitude": lon, "daily": ["temperature_2m_max", "temperature_2m_min", "precipitation_sum"], "past_days": 2, "forecast_days": 1, "models": "best_match", "timezone": "Europe/Rome"},
        headers=HEADERS,
        timeout=(10, 25),
    ).json()
    idx_ieri = res_p["daily"]["time"].index(ieri)
    reale_tmax = res_p["daily"]["temperature_2m_max"][idx_ieri]
    reale_tmin = res_p["daily"]["temperature_2m_min"][idx_ieri]
    reale_pioggia = res_p["daily"]["precipitation_sum"][idx_ieri]

    testo_classifica = aggiorna_storico(loc["id"], oggi, ieri, d, reale_tmax)

    tmax_oggi = [d["temperature_2m_max_ecmwf_ifs025"][0], d["temperature_2m_max_gfs_seamless"][0], d["temperature_2m_max_icon_seamless"][0]]
    tmin_oggi = [d["temperature_2m_min_ecmwf_ifs025"][0], d["temperature_2m_min_gfs_seamless"][0], d["temperature_2m_min_icon_seamless"][0]]
    spread = max(tmax_oggi) - min(tmax_oggi)

    if spread <= 1.2:
        aff_testo, aff_bg = "🟢 Alta affidabilità", "rgba(34, 197, 94, 0.25)"
    elif spread <= 2.5:
        aff_testo, aff_bg = "🟡 Media affidabilità", "rgba(234, 179, 8, 0.3)"
    else:
        aff_testo, aff_bg = "🔴 Bassa affidabilità", "rgba(239, 68, 68, 0.3)"

    cards_giorni = ""
    for i in range(5):
        titolo_g = formatta_giorno(d["time"][i], i)
        icona_g, desc_g = info_meteo(d["weather_code_ecmwf_ifs025"][i])
        e_min, e_max = d["temperature_2m_min_ecmwf_ifs025"][i], d["temperature_2m_max_ecmwf_ifs025"][i]
        g_min, g_max = d["temperature_2m_min_gfs_seamless"][i], d["temperature_2m_max_gfs_seamless"][i]
        i_min, i_max = d["temperature_2m_min_icon_seamless"][i], d["temperature_2m_max_icon_seamless"][i]
        pioggia_m = round((d["precipitation_sum_ecmwf_ifs025"][i] + d["precipitation_sum_gfs_seamless"][i] + d["precipitation_sum_icon_seamless"][i]) / 3, 1)
        badge_pioggia = f"<span class='rain-pill active'>💧 {pioggia_m} mm</span>" if pioggia_m > 0 else "<span class='rain-pill'>Asciutto</span>"
        cards_giorni += f'<div class="day-row"><div class="day-left"><div class="day-icon">{icona_g}</div><div><div class="day-name">{titolo_g}</div><div class="day-desc">{desc_g} • {badge_pioggia}</div></div></div><div class="day-models"><div class="mod-box"><span class="mod-lbl">ECMWF</span><span class="t-min">{e_min}°</span> / <span class="t-max">{e_max}°</span></div><div class="mod-box"><span class="mod-lbl">GFS</span><span class="t-min">{g_min}°</span> / <span class="t-max">{g_max}°</span></div><div class="mod-box"><span class="mod-lbl">ICON</span><span class="t-min">{i_min}°</span> / <span class="t-max">{i_max}°</span></div></div></div>'

    webcam_cards = "".join(
        f'<div class="wc-box"><div class="wc-label">{wc["nome"]}</div><a href="{loc["webcam_url"]}" target="_blank" rel="noopener"><img class="wc-img" data-src="{wc["img"]}" alt="{wc["nome"]}" onerror="this.style.display=\'none\'; this.nextElementSibling.style.display=\'flex\';"><div class="wc-fallback" style="display:none;">📷 Apri diretta {wc["nome"]} ↗</div></a></div>'
        for wc in loc["webcam_imgs"]
    )

    nav_html = "<div class='nav-bar'>" + "".join(
        f"<a href='{item['file_html']}' class='nav-tab {'active' if item['id'] == loc['id'] else ''}'>{item['icona_titolo']} {item['nome']}</a>"
        for item in LOCALITA
    ) + "</div>"

    icona_app = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 180 180'%3E%3Crect width='180' height='180' rx='40' fill='%231e3a8a'/%3E%3Ccircle cx='70' cy='72' r='30' fill='%23facc15'/%3E%3Cpath d='M125 125H62c-15 0-27-11-27-26 0-13 10-24 23-26 5-16 20-27 37-27 21 0 38 17 38 38 0 2 0 4-1 6 11 3 19 13 19 25 0 14-12 26-26 26z' fill='%23ffffff'/%3E%3C/svg%3E"

    with open("template.html", "r", encoding="utf-8") as f:
        html = f.read()

    sostituzioni = {
        "__ICONA_APP__": icona_app,
        "__NOME_LOC__": loc["nome"],
        "__AFF_BG__": aff_bg,
        "__AFF_TESTO__": aff_testo,
        "__NAV_HTML__": nav_html,
        "__ORA_MODELLI__": datetime.now().strftime("%d/%m %H:%M"),
        "__TMIN_OGGI__": str(round(sum(tmin_oggi) / 3, 1)),
        "__TMAX_OGGI__": str(round(sum(tmax_oggi) / 3, 1)),
        "__SCHEDA_SINOTTICA__": scheda_sinottica,
        "__CARDS_GIORNI__": cards_giorni,
        "__WEBCAM_RETE__": loc["webcam_rete"],
        "__WEBCAM_CARDS__": webcam_cards,
        "__WEBCAM_URL__": loc["webcam_url"],
        "__DATA_IERI__": f"{ieri[8:10]}/{ieri[5:7]}",
        "__REALE_TMIN__": str(reale_tmin),
        "__REALE_TMAX__": str(reale_tmax),
        "__REALE_PIOGGIA__": str(reale_pioggia),
        "__TESTO_CLASSIFICA__": testo_classifica,
        "__LAT__": str(lat),
        "__LON__": str(lon),
        "__ORE_48__": json.dumps([t.split("T")[1] for t in h["time"][:48]]),
        "__ECMWF_48__": json.dumps(h["temperature_2m_ecmwf_ifs025"][:48]),
        "__GFS_48__": json.dumps(h["temperature_2m_gfs_seamless"][:48]),
        "__ICON_48__": json.dumps(h["temperature_2m_icon_seamless"][:48]),
    }

    for k, v in sostituzioni.items():
        html = html.replace(k, v)

    with open(loc["file_html"], "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Pagina {loc['file_html']} aggiornata con successo!", flush=True)


for loc in LOCALITA:
    genera_pagina(loc)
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
        "icona_titolo": "📍",
        "lat": 44.598,
        "lon": 10.695,
        "file_html": "index.html",
        "contesto_ai": "Scandiano (Emilia-Romagna, pedecollina)",
        "focus_ai": "temperature, nebbie o sole, vento, precipitazioni",
        "webcam_url": "https://www.reggioemiliameteo.it/webcam-scandiano.php",
        "webcam_rete": "ReggioEmiliaMeteo • Scandiano & Pedecollina",
        "webcam_imgs": [
            {"nome": "Scandiano Centro / Rocca", "img": "https://www.reggioemiliameteo.it/webcam/scandiano/current.jpg"},
            {"nome": "Albinea / Colline Reggiane", "img": "https://www.reggioemiliameteo.it/webcam/albinea/current.jpg"},
        ],
    },
    {
        "id": "lama_mocogno",
        "nome": "Lama Mocogno",
        "icona_titolo": "🏔️",
        "lat": 44.307,
        "lon": 10.731,
        "file_html": "lama-mocogno.html",
        "contesto_ai": "Lama Mocogno (Appennino Modenese, 840 m s.l.m.)",
        "focus_ai": "temperature, gelate, vento di crinale, pioggia o neve",
        "webcam_url": "https://www.emiliaromagnacams.com/modena/lama-mocogno",
        "webcam_rete": "EmiliaRomagnaMeteo • Lama Mocogno & Crinale",
        "webcam_imgs": [
            {"nome": "Lama Mocogno (840 m)", "img": "https://www.emiliaromagnacams.com/webcam/lamamocogno/current.jpg"},
            {"nome": "Passo del Lupo / Cimone", "img": "https://www.emiliaromagnacams.com/webcam/passodellupo/current.jpg"},
        ],
    },
]

GIORNI_SETTIMANA = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]


def scarica_tutti_modelli(lat, lon):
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
            print(f"Scaricamento modelli per ({lat}, {lon}) - tentativo {i + 1}/4...", flush=True)
            r = requests.get(BASE_API, params=params, headers=HEADERS, timeout=(10, 25))
            r.raise_for_status()
            return r.json()
        except requests.exceptions.RequestException as e:
            print(f"Tentativo {i + 1}/4 fallito: {e}", flush=True)
            if i == 3:
                raise
            time.sleep(3)


def formatta_giorno(data_str, indice):
    dt = datetime.strptime(data_str, "%Y-%m-%d")
    nome = GIORNI_SETTIMANA[dt.weekday()]
    data_breve = dt.strftime("%d/%m")
    if indice == 0:
        return f"Oggi <span class='sub-date'>({data_breve})</span>"
    if indice == 1:
        return f"Domani <span class='sub-date'>({data_breve})</span>"
    return f"{nome} <span class='sub-date'>({data_breve})</span>"


def info_meteo(codice):
    if codice is None or pd.isna(codice):
        return "❓", "Non disp."
    c = int(codice)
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


def genera_scheda_sinottica(loc, d, h):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return ""

    righe_dati = []
    for idx in range(5):
        dt_str = d["time"][idx]
        h_start, h_end = idx * 24, (idx + 1) * 24
        p_g = [x for x in h.get("pressure_msl_gfs_seamless", [])[h_start:h_end] if x is not None]
        z_g = [x for x in h.get("geopotential_height_500hPa_gfs_seamless", [])[h_start:h_end] if x is not None]
        press_str = f" | Pressione: {round(sum(p_g)/len(p_g))} hPa" if p_g else ""
        press_str += f" | Z500: {round(sum(z_g)/len(z_g))} m" if z_g else ""

        righe_dati.append(
            f"- {dt_str}: "
            f"ECMWF {d['temperature_2m_min_ecmwf_ifs025'][idx]}°/{d['temperature_2m_max_ecmwf_ifs025'][idx]}° ({d['precipitation_sum_ecmwf_ifs025'][idx]}mm), "
            f"GFS {d['temperature_2m_min_gfs_seamless'][idx]}°/{d['temperature_2m_max_gfs_seamless'][idx]}° ({d['precipitation_sum_gfs_seamless'][idx]}mm), "
            f"ICON {d['temperature_2m_min_icon_seamless'][idx]}°/{d['temperature_2m_max_icon_seamless'][idx]}° ({d['precipitation_sum_icon_seamless'][idx]}mm)"
            f"{press_str}"
        )

    ora_agg = datetime.now().strftime("%d/%m %H:%M")
    prompt = f"""
    Sei un meteorologo esperto. Analizza questi dati ECMWF, GFS e ICON per {loc['contesto_ai']} nei prossimi 5 giorni:
    {chr(10).join(righe_dati)}
    Scrivi due brevi paragrafi HTML senza markdown:
    1. <p style="margin:0 0 8px 0;"><strong>Analisi tecnica:</strong> confronto sintetico tra ECMWF, GFS e ICON (pressione, Z500, anticiclone vs saccature).</p>
    2. <p style="margin:0; background:#f8fafc; padding:8px 10px; border-radius:8px;"><strong>In parole povere, che tempo farà?</strong> traduzione pratica giorno per giorno per {loc['nome']} ({loc['focus_ai']}).</p>
    Massimo 115 parole totali.
    """

    client = genai.Client(api_key=api_key)
    for tentativo in range(3):
        try:
            print(f"Generazione analisi AI per {loc['nome']}...", flush=True)
            response = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
            testo_html = response.text.replace("```html", "").replace("```", "").strip()
            return f'<div class="card" style="border-left: 4px solid #1e3a8a;"><h2>🧭 ANALISI SINOTTICA & TENDENZA <span style="font-size:0.75rem; font-weight:normal; color:#64748b;">Agg. {ora_agg}</span></h2><div style="font-size: 0.85rem; line-height: 1.5; color: #334155;">{testo_html}</div></div>'
        except Exception as e:
            print(f"Tentativo AI {tentativo + 1}/3 fallito: {e}", flush=True)
            time.sleep(3)
    return ""


def aggiorna_storico(loc_id, oggi, ieri, d, reale_tmax):
    colonne = ["localita", "data_previsione", "target_data", "ecmwf_tmax", "gfs_tmax", "icon_tmax", "ecmwf_pioggia", "gfs_pioggia", "icon_pioggia", "reale_tmax"]
    nuova_riga = {
        "localita": loc_id,
        "data_previsione": oggi,
        "target_data": d["time"][1],
        "ecmwf_tmax": d["temperature_2m_max_ecmwf_ifs025"][1],
        "gfs_tmax": d["temperature_2m_max_gfs_seamless"][1],
        "icon_tmax": d["temperature_2m_max_icon_seamless"][1],
        "ecmwf_pioggia": d["precipitation_sum_ecmwf_ifs025"][1],
        "gfs_pioggia": d["precipitation_sum_gfs_seamless"][1],
        "icon_pioggia": d["precipitation_sum_icon_seamless"][1],
        "reale_tmax": None,
    }

    if os.path.exists(STORICO_FILE):
        df_storico = pd.read_csv(STORICO_FILE)
        if "localita" not in df_storico.columns:
            df_storico["localita"] = "scandiano"
    else:
        df_storico = pd.DataFrame(columns=colonne)

    mask_ieri = (df_storico["localita"] == loc_id) & (df_storico["target_data"] == ieri)
    if mask_ieri.any():
        df_storico.loc[mask_ieri, "reale_tmax"] = reale_tmax

    df_storico = df_storico[~((df_storico["localita"] == loc_id) & (df_storico["data_previsione"] == oggi))]
    df_storico = pd.concat([df_storico, pd.DataFrame([nuova_riga])], ignore_index=True)
    df_storico.to_csv(STORICO_FILE, index=False)

    verificati = df_storico[df_storico["localita"] == loc_id].dropna(subset=["reale_tmax"])
    if len(verificati) > 0:
        err_e = (verificati["ecmwf_tmax"] - verificati["reale_tmax"]).abs().mean()
        err_g = (verificati["gfs_tmax"] - verificati["reale_tmax"]).abs().mean()
        err_i = (verificati["icon_tmax"] - verificati["reale_tmax"]).abs().mean()
        return f"<div class='score-grid'><div class='score-pill'><strong>ECMWF</strong><span>{max(0, round(100 - err_e * 10))}%</span><small>err. {err_e:.1f}°C</small></div><div class='score-pill'><strong>ICON</strong><span>{max(0, round(100 - err_i * 10))}%</span><small>err. {err_i:.1f}°C</small></div><div class='score-pill'><strong>GFS</strong><span>{max(0, round(100 - err
