from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
import os
import socket
import time
import numpy as np
import pandas as pd
import requests
import urllib3.util.connection as urllib3_cn
from google import genai

TZ = ZoneInfo("Europe/Rome")
STORICO_FILE = "storico_meteo.csv"
BOLLETTINO_FILE = "bollettini_bigiornalieri.json"
CACHE_MODELLI_FILE = "modelli_cache.json"
REALI_FILE = "reali_live.json"
BASE_API = "[https://api.open-meteo.com/v1/forecast](https://api.open-meteo.com/v1/forecast)"
HEADERS = {"User-Agent": "MeteoMultiZonaApp/4.4"}

LOCALITA = [
    {
        "id": "scandiano",
        "nome": "Scandiano",
        "icona": "\U0001f4cd",
        "lat": 44.598,
        "lon": 10.695,
        "alt": 95,
        "file": "index.html",
        "arpae_stazioni": ["Ca' de' Caroli", "Scandiano"],
        "ai_loc": "Scandiano (Emilia-Romagna, pedecollina, 95 m)",
        "ai_focus": "nebbie o inversioni in bassa/pedecollina, sole, ventilazione, precipitazioni",
        "wc_list": [
            ("meteoblue \u2022 Webcam Scandiano", "[https://www.meteoblue.com/it/tempo/webcams/scandiano_italia_3166989](https://www.meteoblue.com/it/tempo/webcams/scandiano_italia_3166989)"),
            ("Windy \u2022 Webcam & Mappa Scandiano", "[https://www.windy.com/it/-Webcam/Italia/Emilia-Romagna/Scandiano/webcams/1450284965?44.598,10.695,11](https://www.windy.com/it/-Webcam/Italia/Emilia-Romagna/Scandiano/webcams/1450284965?44.598,10.695,11)"),
        ],
    },
    {
        "id": "ca_masera",
        "nome": "Ca' Masera",
        "icona": "\U0001f3d4\ufe0f",
        "lat": 44.3186056,
        "lon": 10.7476027,
        "alt": 820,
        "file": "ca-masera.html",
        "arpae_stazioni": ["Sassostorno", "Lama Mocogno", "Pavullo"],
        "ai_loc": "Ca' Masera - Via Ponte Ercole 12 (Appennino Modenese, 820 m)",
        "ai_focus": "esposizione appenninica, inversioni in valle, ventilazione, precipitazioni o quota neve",
        "wc_list": [
            ("meteoblue \u2022 Webcam Ca' Masera / Ponte Ercole", "[https://www.meteoblue.com/it/tempo/webcams/lama-mocogno_italia_3175208](https://www.meteoblue.com/it/tempo/webcams/lama-mocogno_italia_3175208)"),
            ("Appennino Modenese \u2022 Webcam Live", "[https://www.appenninomodenese.net/webcam/](https://www.appenninomodenese.net/webcam/)"),
        ],
    },
]

GIORNI = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]


def _allowed_gai_family():
    return socket.AF_INET


# Forza IPv4 per evitare timeout SSL/handshake su IPv6 nei runner GitHub Actions verso Cloudflare/Open-Meteo
urllib3_cn.allowed_gai_family = _allowed_gai_family


def _nuova_sessione():
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


HTTP_SESSION = _nuova_sessione()


def get_with_retry(url, params=None, retries=5):
    global HTTP_SESSION
    for i in range(retries):
        try:
            r = HTTP_SESSION.get(url, params=params, timeout=(25, 90))
            r.raise_for_status()
            return r.json()
        except requests.exceptions.RequestException as e:
            print(f"Errore tentativo {i+1}/{retries}: {e}", flush=True)
            try:
                HTTP_SESSION.close()
            except Exception:
                pass
            HTTP_SESSION = _nuova_sessione()
            if i == retries - 1:
                raise
            time.sleep(3 * (i + 1))


def scarica_reali_arpae():
    """Legge le temperature reali dalle stazioni ufficiali ARPAE Emilia-Romagna (con cache di sicurezza)."""
    cache_reali = {}
    if os.path.exists(REALI_FILE):
        try:
            with open(REALI_FILE, "r", encoding="utf-8") as f:
                cache_reali = json.load(f)
        except Exception:
            cache_reali = {}

    url_arpae = "[https://simc.arpae.it/dext3r/api/v1/stations/latest](https://simc.arpae.it/dext3r/api/v1/stations/latest)"
    try:
        print("Scarico temperature reali da ARPAE...", flush=True)
        dati = get_with_retry(url_arpae, retries=2)
        if isinstance(dati, list):
            for loc in LOCALITA:
                trovata = None
                for nome_cercato in loc.get("arpae_stazioni", []):
                    for st in dati:
                        nome_st = str(st.get("name", "") or st.get("nome", ""))
                        if nome_cercato.lower() in nome_st.lower():
                            t_val = st.get("temperature") or st.get("t") or st.get("temp")
                            if t_val is not None:
                                trovata = {
                                    "temp": round(float(t_val), 1),
                                    "ur": st.get("humidity") or st.get("ur"),
                                    "stazione": nome_st,
                                    "ora": str(st.get("time") or st.get("date") or datetime.now(TZ).strftime("%H:%M"))[-5:],
                                }
                                break
                    if trovata:
                        break
                if trovata:
                    cache_reali[loc["id"]] = trovata
                    print(f"Reale ARPAE {loc['nome']} ({trovata['stazione']}): {trovata['temp']}°", flush=True)
    except Exception as e:
        print(f"ARPAE non raggiungibile al momento ({e}): uso ultimo dato reale in cache se presente.", flush=True)

    try:
        with open(REALI_FILE, "w", encoding="utf-8") as f:
            json.dump(cache_reali, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

    return cache_reali


def scarica_modelli(lat, lon, alt):
    print(f"Scarico modelli 7 giorni ({lat},{lon}, {alt}m)...", flush=True)
    richieste = [
        (
            "ecmwf_ifs025",
            ["weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_sum"],
            ["temperature_2m", "precipitation", "pressure_msl", "geopotential_height_500hPa"],
        ),
        (
            "gfs_seamless",
            ["temperature_2m_max", "temperature_2m_min", "precipitation_sum"],
            ["pressure_msl", "geopotential_height_500hPa", "freezing_level_height"],
        ),
        (
            "icon_seamless",
            ["temperature_2m_max", "temperature_2m_min", "precipitation_sum"],
            [],
        ),
    ]

    risultato = {"daily": {}, "hourly": {}}
    for mod, daily_vars, hourly_vars in richieste:
        params = {
            "latitude": lat,
            "longitude": lon,
            "elevation": alt,
            "daily": daily_vars,
            "models": mod,
            "timezone": "Europe/Rome",
            "forecast_days": 7,
        }
        if hourly_vars:
            params["hourly"] = hourly_vars

        dati = get_with_retry(BASE_API, params)

        for k, v in dati.get("daily", {}).items():
            if k == "time":
                risultato["daily"]["time"] = v
            else:
                chiave = k if k.endswith(f"_{mod}") else f"{k}_{mod}"
                risultato["daily"][chiave] = v

        for k, v in dati.get("hourly", {}).items():
            if k == "time":
                risultato["hourly"]["time"] = v
            else:
                chiave = k if k.endswith(f"_{mod}") else f"{k}_{mod}"
                risultato["hourly"][chiave] = v

        time.sleep(0.5)

    return risultato


def giorno_str(data_s, idx):
    dt = datetime.strptime(data_s, "%Y-%m-%d")
    b = dt.strftime("%d/%m")
    if idx == 0:
        return f"Oggi <span class='sub'>{b}</span>"
    if idx == 1:
        return f"Domani <span class='sub'>{b}</span>"
    return f"{GIORNI[dt.weekday()]} <span class='sub'>{b}</span>"


def icona_meteo(c):
    if c is None or pd.isna(c):
        return "\u2753", "N/D"
    c = int(c)
    if c == 0:
        return "\u2600\ufe0f", "Sereno"
    if c in [1, 2]:
        return "\u26c5", "Poco nuv."
    if c == 3:
        return "\u2601\ufe0f", "Nuvoloso"
    if c in [45, 48]:
        return "\U0001f32b\ufe0f", "Nebbia"
    if c in [51, 53, 55, 56, 57]:
        return "\U0001f326\ufe0f", "Pioviggine"
    if c in [61, 63, 65, 66, 67, 80, 81, 82]:
        return "\U0001f327\ufe0f", "Pioggia"
    if c in [71, 73, 75, 77, 85, 86]:
        return "\u2744\ufe0f", "Neve"
    if c in [95, 96, 99]:
        return "\u26c8\ufe0f", "Temporale"
    return "\U0001f324\ufe0f", "Variabile"


def calcola_allerte(loc, d, h):
    allerte = []
    tmin_list = d.get("temperature_2m_min_ecmwf_ifs025") or []
    tmin_oggi = tmin_list[0] if len(tmin_list) > 0 else None
    tmin_dom = tmin_list[1] if len(tmin_list) > 1 else None

    candidati_min = [t for t in (tmin_oggi, tmin_dom) if t is not None and t <= 0.5]
    if candidati_min:
        t_ref = min(candidati_min)
        allerte.append(("\u2744\ufe0f", f"Rischio gelata ({t_ref:.1f}\u00b0)", "al-ice"))

    prec_24 = [x for x in (h.get("precipitation_ecmwf_ifs025") or [])[:24] if x is not None]
    if sum(prec_24) >= 15:
        allerte.append(("\U0001f327\ufe0f", f"Piogge abbondanti nelle 24h (~{round(sum(prec_24))} mm)", "al-rain"))

    zt_24 = [x for x in (h.get("freezing_level_height_gfs_seamless") or [])[:24] if x is not None]
    if zt_24 and loc["alt"] >= 600:
        zt_min = round(min(zt_24))
        if zt_min <= loc["alt"] + 250 and sum(prec_24) > 0.5:
            allerte.append(("\U0001f328\ufe0f", f"Quota neve bassa (0\u00b0C fino a {zt_min} m)", "al-snow"))

    if not allerte:
        return ""
    badges = "".join(f"<span class='al-badge {cls}'>{ic} {txt}</span>" for ic, txt, cls in allerte)
    return f"<div class='al-bar'>{badges}</div>"


def _fascia_giornaliera(now_it):
    if now_it.hour < 15:
        return "Mattina", "\u2600\ufe0f BOLLETTINO MATTUTINO (168 ORE)"
    return "Sera", "\U0001f319 BOLLETTINO SERALE (168 ORE)"


def _costruisci_analisi_strutturata_fallback(loc, d, h, fascia):
    n = min(7, len(d["time"]))
    p_ec_days, p_gfs_days, z_ec_days, z_gfs_days, zt_all = [], [], [], [], []
    giorni_pioggia_ec, giorni_pioggia_gfs = [], []

    for i in range(n):
        s, e = i * 24, (i + 1) * 24
        pe = [x for x in (h.get("pressure_msl_ecmwf_ifs025") or [])[s:e] if x is not None]
        pg = [x for x in (h.get("pressure_msl_gfs_seamless") or [])[s:e] if x is not None]
        ze = [x for x in (h.get("geopotential_height_500hPa_ecmwf_ifs025") or [])[s:e] if x is not None]
        zg = [x for x in (h.get("geopotential_height_500hPa_gfs_seamless") or [])[s:e] if x is not None]
        zt = [x for x in (h.get("freezing_level_height_gfs_seamless") or [])[s:e] if x is not None]
        if pe:
            p_ec_days.append(sum(pe) / len(pe))
        if pg:
            p_gfs_days.append(sum(pg) / len(pg))
        if ze:
            z_ec_days.append(sum(ze) / len(ze))
        if zg:
            z_gfs_days.append(sum(zg) / len(zg))
        if zt:
            zt_all.extend(zt)

        dt_label = datetime.strptime(d["time"][i], "%Y-%m-%d").strftime("%d/%m")
        if (d["precipitation_sum_ecmwf_ifs025"][i] or 0) >= 1.0:
            giorni_pioggia_ec.append(f"{dt_label} ({round(d['precipitation_sum_ecmwf_ifs025'][i], 1)} mm)")
        if (d["precipitation_sum_gfs_seamless"][i] or 0) >= 1.0:
            giorni_pioggia_gfs.append(f"{dt_label} ({round(d['precipitation_sum_gfs_seamless'][i], 1)} mm)")

    rain_ec_tot = round(sum(x or 0 for x in d["precipitation_sum_ecmwf_ifs025"][:n]), 1)
    rain_gfs_tot = round(sum(x or 0 for x in d["precipitation_sum_gfs_seamless"][:n]), 1)

    p_str = (
        f"pressione al suolo media tra {round(min(p_ec_days))} e {round(max(p_ec_days))} hPa per ECMWF "
        f"contro {round(min(p_gfs_days))}\u2013{round(max(p_gfs_days))} hPa per GFS"
        if p_ec_days and p_gfs_days else "campo barico livellato"
    )
    z_str = (
        f"; geopotenziale Z500 compreso tra {round(min(z_ec_days))} e {round(max(z_ec_days))} m (ECMWF) "
        f"e {round(min(z_gfs_days))}\u2013{round(max(z_gfs_days))} m (GFS)"
        if z_ec_days and z_gfs_days else ""
    )
    zt_str = (
        f"Zero termico tra {round(min(zt_all))} m e {round(max(zt_all))} m nelle 168 ore."
        if zt_all else ""
    )

    dp_ec = round(p_ec_days[-1] - p_ec_days[0], 1) if len(p_ec_days) >= 2 else 0
    dz_ec = round(z_ec_days[-1] - z_ec_days[0]) if len(z_ec_days) >= 2 else 0
    dz_gfs = round(z_gfs_days[-1] - z_gfs_days[0]) if len(z_gfs_days) >= 2 else 0

    if dz_ec < -60 or dp_ec < -5:
        mov_config = (
            f"<b>Cedimento anticiclonico e apertura a saccature:</b> geopotenziali in flessione ({dz_ec:+} m ECMWF, {dz_gfs:+} m GFS) "
            f"e pressione in calo ({dp_ec:+} hPa). Lo scenario principale vede l'avvicinamento di correnti instabili atlantiche/nord-occidentali; "
            f"l'ipotesi alternativa resta legata a un rallentamento della saccatura ad ovest con richiamo mite meridionale in quota."
        )
    elif dz_ec > 60 or dp_ec > 5:
        mov_config = (
            f"<b>Consolidamento di un promontorio anticiclonico:</b> geopotenziali in rialzo ({dz_ec:+} m ECMWF, {dz_gfs:+} m GFS) "
            f"e pressione in aumento ({dp_ec:+} hPa). Configurazione orientata alla tenuta barica sull'area centro-mediterranea "
            f"con sbarramento alle correnti atlantiche; possibile variante con infiltrazioni più fresche lungo il bordo orientale."
        )
    else:
        mov_config = (
            f"<b>Circolazione di transizione e ondulazioni del flusso:</b> Z500 in oscillazione contenuta ({dz_ec:+} m ECMWF, {dz_gfs:+} m GFS; "
            f"variazione barica {dp_ec:+} hPa). Il bivio evolutivo alle 120\u2013168 ore si gioca tra la tenuta del promontorio con stabilità/inversioni "
            f"e l'affondo di una saccatura o rientro fresco orientale in caso di spostamento dell'asse anticiclonico verso ovest."
        )

    pioggia_txt_ec = ", ".join(giorni_pioggia_ec) if giorni_pioggia_ec else "nessun passaggio rilevante"
    pioggia_txt_gfs = ", ".join(giorni_pioggia_gfs) if giorni_pioggia_gfs else "nessun passaggio rilevante"

    pioggia_semplice = (
        f"Quadro settimanale prevalentemente asciutto su {loc['nome']} ({rain_ec_tot} mm ECMWF / {rain_gfs_tot} mm GFS), "
        f"con fasi stabili alternate a possibili velature o foschie."
        if max(rain_ec_tot, rain_gfs_tot) < 2.0 else
        f"Settimana con passaggi più dinamici o piovosi alternati a pause: cumulata stimata intorno a {rain_ec_tot} mm per ECMWF e {rain_gfs_tot} mm per GFS."
    )

    return (
        f'<div style="margin:0 0 10px 0;">'
        f'<strong>\U0001f52c Analisi generale (ECMWF vs GFS \u2022 Orizzonte 168 ore):</strong>'
        f'<ul style="margin:6px 0 0 18px;padding:0;line-height:1.45;">'
        f'<li><b>Impianto sinottico e geopotenziali:</b> {p_str}{z_str}. {zt_str}</li>'
        f'<li><b>Segnale precipitativo (168h):</b> cumulata totale <b>{rain_ec_tot} mm</b> su ECMWF ({pioggia_txt_ec}) contro <b>{rain_gfs_tot} mm</b> su GFS ({pioggia_txt_gfs}).</li>'
        f'<li><b>Possibili sviluppi e movimento delle configurazioni:</b> {mov_config}</li>'
        f'</ul></div>'
        f'<div style="margin:0;background:#f8fafc;padding:10px 12px;border-radius:8px;border-left:3px solid #0284c7;line-height:1.45;">'
        f'<strong>\U0001f5e3\ufe0f In parole povere, che tempo farà nei prossimi 7 giorni?</strong><br>'
        f'{pioggia_semplice} Su {loc["nome"]} ({loc["alt"]} m) il focus resta su {loc["ai_focus"]} nell\'evoluzione tra inizio settimana e fine periodo.'
        f'</div>'
    )


def testo_ai(loc, d, h, ora_agg, now_it=None):
    if now_it is None:
        now_it = datetime.now(TZ)
    oggi = now_it.strftime("%Y-%m-%d")
    fascia, titolo_bollettino = _fascia_giornaliera(now_it)

    cache = {}
    if os.path.exists(BOLLETTINO_FILE):
        try:
            with open(BOLLETTINO_FILE, "r", encoding="utf-8") as f:
                cache = json.load(f)
        except Exception:
            cache = {}

    loc_cache = cache.setdefault(loc["id"], {})
    giorno_cache = loc_cache.setdefault(oggi, {})

    n_giorni = min(7, len(d["time"]))
    key = os.environ.get("GEMINI_API_KEY")
    if key:
        righe = []
        for i in range(n_giorni):
            s, e = i * 24, (i + 1) * 24
            pe = [x for x in (h.get("pressure_msl_ecmwf_ifs025") or [])[s:e] if x is not None]
            pg = [x for x in (h.get("pressure_msl_gfs_seamless") or [])[s:e] if x is not None]
            ze = [x for x in (h.get("geopotential_height_500hPa_ecmwf_ifs025") or [])[s:e] if x is not None]
            zg = [x for x in (h.get("geopotential_height_500hPa_gfs_seamless") or [])[s:e] if x is not None]
            zt = [x for x in (h.get("freezing_level_height_gfs_seamless") or [])[s:e] if x is not None]

            sinottica = []
            if pe and pg:
                sinottica.append(f"P(EC/GFS):{round(sum(pe)/len(pe))}/{round(sum(pg)/len(pg))}hPa")
            if ze and zg:
                sinottica.append(f"Z500(EC/GFS):{round(sum(ze)/len(ze))}/{round(sum(zg)/len(zg))}m")
            if zt:
                sinottica.append(f"ZeroTermico:{round(min(zt))}-{round(max(zt))}m")
            extra = " | " + " ".join(sinottica) if sinottica else ""

            righe.append(
                f"- Giorno {i+1} ({d['time'][i]}): ECMWF pioggia {d['precipitation_sum_ecmwf_ifs025'][i]}mm, "
                f"GFS pioggia {d['precipitation_sum_gfs_seamless'][i]}mm{extra}"
            )
        prompt = (
            f"Sei un meteorologo sinottico. Redigi il {titolo_bollettino} per {loc['ai_loc']} "
            f"con un'analisi generale e sinottica sull'intera sequenza a 168 ore (7 giorni) tra ECMWF e GFS, "
            f"senza fare elenchi o confronti dettagliati di singole temperature minime/massime, ma concentrandoti su "
            f"pressione, geopotenziali Z500, zero termico, precipitazioni e movimento delle configurazioni bariche:\n" + "\n".join(righe) +
            '\nRispondi SOLO con HTML pulito (senza blocchi di codice markdown) usando ESATTAMENTE questa struttura:\n'
            '<div style="margin:0 0 10px 0;"><strong>\U0001f52c Analisi generale (ECMWF vs GFS \u2022 Orizzonte 168 ore):</strong>'
            '<ul style="margin:6px 0 0 18px;padding:0;line-height:1.45;">'
            '<li><b>Impianto sinottico e geopotenziali:</b> evoluzione pressione al suolo (hPa), Z500 e quota zero termico (m) tra ECMWF e GFS.</li>'
            '<li><b>Segnale precipitativo (168h):</b> fasi asciutte o passaggi perturbati/nevosi attesi nei 7 giorni secondo i due modelli.</li>'
            '<li><b>Possibili sviluppi e movimento delle configurazioni:</b> dinamica attesa delle figure bariche (promontori, saccature, flussi atlantici o rientri orientali) e scenario principale vs alternativo.</li>'
            '</ul></div>'
            f'<div style="margin:0;background:#f8fafc;padding:10px 12px;border-radius:8px;border-left:3px solid #0284c7;line-height:1.45;">'
            f'<strong>\U0001f5e3\ufe0f In parole povere, che tempo farà nei prossimi 7 giorni?</strong><br>'
            f'Sintesi generale chiara e pratica per tutti ({loc["ai_focus"]}) sull\'andamento dei prossimi 7 giorni (max 210 parole totali).</div>'
        )
        client = genai.Client(api_key=key)
        bt = "\x60" * 3
        for _ in range(3):
            try:
                res = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
                if res and res.text:
                    txt = res.text.replace(bt + "html", "").replace(bt, "").strip()
                    giorno_cache[fascia] = {"agg": ora_agg, "html": txt}
                    with open(BOLLETTINO_FILE, "w", encoding="utf-8") as f:
                        json.dump(cache, f, ensure_ascii=False, indent=2)
                    break
            except Exception as err:
                print(f"AI retry: {err}", flush=True)
                time.sleep(3)

    scelto = giorno_cache.get(fascia)
    if not scelto:
        txt_fb = _costruisci_analisi_strutturata_fallback(loc, d, h, fascia)
        giorno_cache[fascia] = {"agg": ora_agg, "html": txt_fb}
        try:
            with open(BOLLETTINO_FILE, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        scelto = giorno_cache[fascia]

    agg_mostrato = scelto.get("agg", ora_agg)
    return (
        f'<details id="a_boll" style="border-left:4px solid #1e3a8a;">'
        f'<summary><span>{titolo_bollettino} <span class="muted">Agg. {agg_mostrato}</span></span><span class="hint">Apri \u25bc</span></summary>'
        f'<div class="ab"><div class="ai-txt">{scelto["html"]}</div></div>'
        f'</details>'
    )


def storico_modelli(loc_id, oggi, ieri, d, reale_tmax, reale_tmin, reale_rain):
    cols = [
        "localita", "data_previsione", "target_data",
        "ecmwf_tmax", "gfs_tmax", "icon_tmax",
        "ecmwf_tmin", "gfs_tmin", "icon_tmin",
        "ecmwf_rain", "gfs_rain", "icon_rain",
        "reale_tmax", "reale_tmin", "reale_rain",
    ]
    num_cols = [c for c in cols if c not in ("localita", "data_previsione", "target_data")]

    row = {
        "localita": str(loc_id),
        "data_previsione": oggi,
        "target_data": d["time"][1],
        "ecmwf_tmax": d["temperature_2m_max_ecmwf_ifs025"][1],
        "gfs_tmax": d["temperature_2m_max_gfs_seamless"][1],
        "icon_tmax": d["temperature_2m_max_icon_seamless"][1],
        "ecmwf_tmin": d["temperature_2m_min_ecmwf_ifs025"][1],
        "gfs_tmin": d["temperature_2m_min_gfs_seamless"][1],
        "icon_tmin": d["temperature_2m_min_icon_seamless"][1],
        "ecmwf_rain": d["precipitation_sum_ecmwf_ifs025"][1],
        "gfs_rain": d["precipitation_sum_gfs_seamless"][1],
        "icon_rain": d["precipitation_sum_icon_seamless"][1],
        "reale_tmax": np.nan,
        "reale_tmin": np.nan,
        "reale_rain": np.nan,
    }
    if os.path.exists(STORICO_FILE):
        df = pd.read_csv(STORICO_FILE, dtype={"localita": str, "data_previsione": str, "target_data": str})
        for c in cols:
            if c not in df.columns:
                df[c] = "scandiano" if c == "localita" else np.nan
        df = df[cols]
    else:
        df = pd.DataFrame(columns=cols)

    for c in num_cols:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    m = (df["localita"] == str(loc_id)) & (df["target_data"] == ieri)
    if m.any():
        if reale_tmax is not None:
            df.loc[m, "reale_tmax"] = float(reale_tmax)
        if reale_tmin is not None:
            df.loc[m, "reale_tmin"] = float(reale_tmin)
        if reale_rain is not None:
            df.loc[m, "reale_rain"] = float(reale_rain)

    df = df[~((df["localita"] == str(loc_id)) & (df["data_previsione"] == oggi))]
    row_df = pd.DataFrame([row], columns=cols)
    for c in num_cols:
        row_df[c] = pd.to_numeric(row_df[c], errors="coerce")

    df = pd.concat([df, row_df], ignore_index=True)
    df.to_csv(STORICO_FILE, index=False)

    v = df[df["localita"] == str(loc_id)].dropna(subset=["reale_tmax"])
    if len(v) == 0:
        return "<p class='muted'>Raccolta dati avviata oggi. Pagella disponibile da domani!</p>"

    def calc_stats(mod):
        err_max = (v[f"{mod}_tmax"] - v["reale_tmax"]).abs().mean()
        v_min = v.dropna(subset=[f"{mod}_tmin", "reale_tmin"])
        err_min = (v_min[f"{mod}_tmin"] - v_min["reale_tmin"]).abs().mean() if len(v_min) else err_max
        err_tot = (err_max + err_min) / 2
        score = max(0, round(100 - err_tot * 10))
        return score, err_max, err_min

    se, emax_e, emin_e = calc_stats("ecmwf")
    si, emax_i, emin_i = calc_stats("icon")
    sg, emax_g, emin_g = calc_stats("gfs")

    return (
        "<div class='score-grid'>"
        f"<div class='pill'><strong>ECMWF</strong><span>{se}%</span><small>Max \u00b1{emax_e:.1f}\u00b0 \u2022 Min \u00b1{emin_e:.1f}\u00b0</small></div>"
        f"<div class='pill'><strong>ICON</strong><span>{si}%</span><small>Max \u00b1{emax_i:.1f}\u00b0 \u2022 Min \u00b1{emin_i:.1f}\u00b0</small></div>"
        f"<div class='pill'><strong>GFS</strong><span>{sg}%</span><small>Max \u00b1{emax_g:.1f}\u00b0 \u2022 Min \u00b1{emin_g:.1f}\u00b0</small></div>"
        "</div>"
    )


def crea_pagina(loc, altri_dati, reali_arpae):
    print(f"=== {loc['nome']} ===", flush=True)
    now_it = datetime.now(TZ)
    ora_agg = now_it.strftime("%d/%m %H:%M")
    oggi = now_it.strftime("%Y-%m-%d")
    ieri = (now_it - timedelta(days=1)).strftime("%Y-%m-%d")

    lat, lon = loc["lat"], loc["lon"]
    res = altri_dati[loc["id"]]
    d, h = res["daily"], res["hourly"]
    ai_html = testo_ai(loc, d, h, ora_agg, now_it)
    allerte_html = calcola_allerte(loc, d, h)

    reale_loc = reali_arpae.get(loc["id"])
    temp_reale_iniziale = f"{reale_loc['temp']}\u00b0" if reale_loc else "--\u00b0"
    temp_reale_val = reale_loc["temp"] if reale_loc else ""
    ur_reale_iniziale = f"{round(reale_loc['ur'])}" if (reale_loc and reale_loc.get("ur") is not None) else "--"
    fonte_reale_txt = f"ARPAE ({reale_loc['stazione']}) ore {reale_loc['ora']}" if reale_loc else f"ECMWF {ora_agg}"
    ha_reale_js = "true" if reale_loc else "false"

    rp = get_with_retry(
        BASE_API,
        {
            "latitude": lat,
            "longitude": lon,
            "elevation": loc["alt"],
            "daily": ["temperature_2m_max", "temperature_2m_min", "precipitation_sum"],
            "past_days": 2,
            "forecast_days": 1,
            "models": "best_match",
            "timezone": "Europe/Rome",
        },
    )
    rp_times = rp.get("daily", {}).get("time", [])
    if ieri in rp_times:
        idx = rp_times.index(ieri)
        rtmax = rp["daily"]["temperature_2m_max"][idx]
        rtmin = rp["daily"]["temperature_2m_min"][idx]
        rrain = rp["daily"]["precipitation_sum"][idx]
    else:
        rtmax = rtmin = rrain = None
    pagella = storico_modelli(loc["id"], oggi, ieri, d, rtmax, rtmin, rrain)

    tmax_all = [
        d["temperature_2m_max_ecmwf_ifs025"][0],
        d["temperature_2m_max_gfs_seamless"][0],
        d["temperature_2m_max_icon_seamless"][0],
    ]
    tmax_valid = [x for x in tmax_all if x is not None]
    sp = (max(tmax_valid) - min(tmax_valid)) if len(tmax_valid) >= 2 else 0.0
    if sp <= 1.2:
        aff_t, aff_c = "\U0001f7e2 Alta affidabilità", "rgba(34,197,94,.28)"
    elif sp <= 2.5:
        aff_t, aff_c = "\U0001f7e1 Media affidabilità", "rgba(234,179,8,.32)"
    else:
        aff_t, aff_c = "\U0001f534 Bassa affidabilità", "rgba(239,68,68,.32)"

    ec_tmin_oggi = d["temperature_2m_min_ecmwf_ifs025"][0]
    ec_tmax_oggi = d["temperature_2m_max_ecmwf_ifs025"][0]

    n_giorni = min(7, len(d["time"]))
    giorni_html = ""
    wet_codes = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99}
    for i in range(n_giorni):
        wc = d["weather_code_ecmwf_ifs025"][i]
        ic, ds = icona_meteo(wc)
        pm = round(d["precipitation_sum_ecmwf_ifs025"][i] or 0, 1)
        tmin_i = round(d["temperature_2m_min_ecmwf_ifs025"][i]) if d["temperature_2m_min_ecmwf_ifs025"][i] is not None else "-"
        tmax_i = round(d["temperature_2m_max_ecmwf_ifs025"][i]) if d["temperature_2m_max_ecmwf_ifs025"][i] is not None else "-"
        zt_day = [x for x in (h.get("freezing_level_height_gfs_seamless") or [])[i*24:(i+1)*24] if x is not None]
        zt_min_d = round(min(zt_day)) if zt_day else None
        is_snow_d = (zt_min_d is not None and zt_min_d <= loc["alt"] + 150 and pm > 0)
        bg_d = "background:#fee2e2;border-color:#fca5a5" if (pm > 0 or (wc is not None and int(wc) in wet_codes)) else ("background:#dcfce7;border-color:#86efac" if (wc is not None and int(wc) in {0, 1, 2, 3}) else "")
        ico_p = "\u2744\ufe0f" if is_snow_d else "\U0001f4a7"
        rain_txt_d = f"{ico_p}{pm}mm" if pm > 0 else ""
        zt_txt_d = f"0\u00b0:{zt_min_d}m" if zt_min_d is not None else ""
        giorni_html += (
            f"<div class='hc dc' style='{bg_d}'>"
            f"<div class='ht'>{giorno_str(d['time'][i], i)}</div>"
            f"<div class='hi'>{ic}</div>"
            f"<div class='htp'><span class='c1'>{tmin_i}\u00b0</span>/<span class='c2'>{tmax_i}\u00b0</span></div>"
            f"<div class='hrn'>{rain_txt_d}</div>"
            f"<div class='hzt'>{zt_txt_d}</div>"
            f"<div class='dds' style='margin-top:3px'>{ds}</div>"
            f"</div>"
        )

    wc_html = ""
    for nome_w, url_w in loc["wc_list"]:
        wc_html += f"<a class='wc-btn' href='{url_w}' target='_blank' rel='noopener'>\U0001f4f7 {nome_w} \u2197</a>"

    prec_48 = [round(x or 0, 1) for x in (h.get("precipitation_ecmwf_ifs025") or [0]*48)[:48]]

    altra_loc = next((x for x in LOCALITA if x["id"] != loc["id"]), None)
    confronto_js = ""
    confronto_html = ""
    if altra_loc:
        altro_nome_js = json.dumps(altra_loc["nome"])
        altro_reale = reali_arpae.get(altra_loc["id"])
        altro_temp_js = json.dumps(altro_reale["temp"] if altro_reale else None)
        confronto_html = f"<div class='cmp-bar' id='cmp-box'>\u2696\ufe0f Confronto live con <b>{altra_loc['nome']}</b>: calcolo in corso...</div>"
        confronto_js = f"""
        const t1=parseFloat(document.getElementById('tp').dataset.val);
        const altroNome={altro_nome_js};
        const t2Reale={altro_temp_js};
        const aggiornaCmp = (t2, srcLabel) => {{
            if(!isNaN(t1) && typeof t2==='number' && !isNaN(t2)){{
                const diff=Math.round((t2-t1)*10)/10;
                const segno=diff>0?'+':'';
                const inv=(locAlt < {altra_loc['alt']} && diff > 0) ? ' \u2022 \u26a0\ufe0f <b>Inversione termica in atto!</b>' : (locAlt > {altra_loc['alt']} && diff < 0) ? ' \u2022 \u26a0\ufe0f <b>Inversione termica in atto!</b>' : '';
                document.getElementById('cmp-box').innerHTML=`\u2696\ufe0f <b>${{altroNome}}</b> (${{Math.round(t2*10)/10}}\u00b0 ${{srcLabel}}): scarto <b>${{segno}}${{diff}}\u00b0</b>${{inv}}`;
            }} else {{
                document.getElementById('cmp-box').style.display='none';
            }}
        }};
        if (t2Reale !== null) {{
            aggiornaCmp(t2Reale, 'ARPAE');
        }} else {{
            fetch("{BASE_API}?latitude={altra_loc['lat']}&longitude={altra_loc['lon']}&elevation={altra_loc['alt']}&current=temperature_2m&models=best_match&timezone=Europe%2FRome")
            .then(r=>r.json()).then(d2=>{{
                const t2=d2 && d2.current ? d2.current.temperature_2m : NaN;
                aggiornaCmp(t2, '');
            }}).catch(()=>{{document.getElementById('cmp-box').style.display='none'}});
        }}
        """

    nav = "<div class='nav'>" + "".join(
        f"<a href='{x['file']}' class='nt {'act' if x['id']==loc['id'] else ''}'>{x['icona']} {x['nome']}</a>"
        for x in LOCALITA
    ) + "</div>"
    svg = "data:image/svg+xml,%3Csvg xmlns='[http://www.w3.org/2000/svg](http://www.w3.org/2000/svg)' viewBox='0 0 180 180'%3E%3Crect width='180' height='180' rx='40' fill='%231e3a8a'/%3E%3Ccircle cx='70' cy='72' r='30' fill='%23facc15'/%3E%3Cpath d='M125 125H62c-15 0-27-11-27-26 0-13 10-24 23-26 5-16 20-27 37-27 21 0 38 17 38 38 0 2 0 4-1 6 11 3 19 13 19 25 0 14-12 26-26 26z' fill='%23fff'/%3E%3C/svg%3E"

    rtmin_txt = f"{rtmin}\u00b0" if rtmin is not None else "N/D"
    rtmax_txt = f"{rtmax}\u00b0" if rtmax is not None else "N/D"
    rrain_txt = f"{rrain}mm" if rrain is not None else "N/D"

    html = f"""<!DOCTYPE html>
<html lang="it"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="theme-color" content="#1e3a8a">
<link rel="apple-touch-icon" href="{svg}"><title>Meteo {loc['nome']}</title>
<link rel="stylesheet" href="[https://unpkg.com/leaflet@1.9.4/dist/leaflet.css](https://unpkg.com/leaflet@1.9.4/dist/leaflet.css)"/>
<script src="[https://unpkg.com/leaflet@1.9.4/dist/leaflet.js](https://unpkg.com/leaflet@1.9.4/dist/leaflet.js)"></script><script src="[https://cdn.jsdelivr.net/npm/chart.js](https://cdn.jsdelivr.net/npm/chart.js)"></script>
<style>
*{{box-sizing:border-box}}body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#eef2f6;color:#1e293b;margin:0;padding:10px}}
.c{{max-width:820px;margin:0 auto}}.nav{{display:flex;gap:8px;margin-bottom:10px;background:#dde4ee;padding:4px;border-radius:12px}}
.nt{{flex:1;text-align:center;text-decoration:none;padding:11px 8px;border-radius:9px;font-size:.98rem;font-weight:800;color:#475569;transition:all .15s}}.nt.act{{background:#fff;color:#1e3a8a;box-shadow:0 2px 6px rgba(0,0,0,.1)}}
.hero{{background:linear-gradient(135deg,#1e3a8a,#3b82f6);color:#fff;border-radius:12px;padding:9px 12px;margin-bottom:8px;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px}}
.hl{{display:flex;align-items:center;gap:8px}}.nic{{font-size:1.6rem}}.ntm{{font-size:1.5rem;font-weight:800}}.hloc{{font-size:.88rem;font-weight:700}}.hsub{{font-size:.68rem;opacity:.9}}
.hr{{text-align:right;font-size:.72rem;line-height:1.35}}.aff{{display:inline-block;background:{aff_c};padding:1px 6px;border-radius:5px;font-weight:600;font-size:.68rem}}
.rf-btn{{background:rgba(255,255,255,.2);border:1px solid rgba(255,255,255,.35);color:#fff;border-radius:6px;padding:2px 7px;font-size:.68rem;font-weight:700;cursor:pointer;margin-left:4px}}
.cmp-bar{{background:#fff;border-radius:10px;padding:7px 12px;margin-bottom:8px;font-size:.78rem;color:#334155;box-shadow:0 1px 4px rgba(0,0,0,.04);border-left:3px solid #3b82f6}}
.al-bar{{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px}}
.al-badge{{padding:5px 10px;border-radius:8px;font-size:.76rem;font-weight:700;display:inline-flex;align-items:center;gap:4px}}
.al-ice{{background:#e0f2fe;color:#0369a1;border:1px solid #7dd3fc}}
.al-rain{{background:#fef3c7;color:#b45309;border:1px solid #fcd34d}}
.al-snow{{background:#f3e8ff;color:#6b21a8;border:1px solid #d8b4fe}}
.card,details{{background:#fff;border-radius:14px;padding:12px 14px;margin-bottom:10px;box-shadow:0 2px 6px rgba(0,0,0,.04)}}
details{{padding:0;overflow:hidden}}summary{{list-style:none;padding:14px 16px;font-size:1rem;font-weight:800;color:#1e3a8a;cursor:pointer;display:flex;justify-content:space-between;align-items:center;user-select:none}}
summary::-webkit-details-marker{{display:none}}.hint{{font-size:.76rem;font-weight:700;color:#1e40af;background:#eff6ff;padding:5px 12px;border-radius:99px}}.ab{{padding:13px 15px;border-top:1px solid #f1f5f9}}
h2{{margin:0 0 8px;font-size:.92rem;color:#334155;display:flex;justify-content:space-between;align-items:center}}.muted{{font-size:.72rem;font-weight:400;color:#64748b}}.ai-txt{{font-size:.84rem;line-height:1.45}}
.hs{{display:flex;gap:7px;overflow-x:auto;padding-bottom:4px}}.hc{{min-width:82px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:7px 4px;text-align:center;flex-shrink:0}}.hc.dc{{min-width:96px;flex:1}}
.ht{{font-size:.75rem;font-weight:700;color:#475569}}.hi{{font-size:1.25rem;margin:3px 0}}.htp{{font-size:.98rem;font-weight:800}}.hrn{{font-size:.68rem;color:#0284c7;font-weight:700;min-height:13px}}.hzt{{font-size:.65rem;color:#0369a1;background:#e0f2fe;border-radius:4px;padding:1px 3px;font-weight:700;margin-top:2px;display:inline-block}}.hwd{{font-size:.68rem;color:#334155;margin-top:4px;display:flex;align-items:center;justify-content:center;gap:2px}}.w-arr{{display:inline-block;font-weight:900;color:#1e3a8a;font-size:.82rem;line-height:1}}
#rbox{{position:relative}}
#rbox.fs{{position:fixed;inset:0;width:100vw;height:100dvh;z-index:9999;background:#0f172a;display:flex;flex-direction:column}}
#rbox.fs #rmap{{flex:1;height:100%;border-radius:0}}
#rbox.fs .rctrl{{margin:0;border-radius:0;border:none;border-top:1px solid #cbd5e1;padding:12px 16px;background:#fff;z-index:10000}}
#rmap{{width:100%;height:280px;border-radius:10px;background:#e2e8f0;z-index:1}}.rctrl{{display:flex;justify-content:space-between;align-items:center;gap:8px;margin:8px 0 0;background:#f8fafc;padding:7px 10px;border-radius:8px;border:1px solid #e2e8f0}}
.rbtn{{background:#1e3a8a;color:#fff;border:none;border-radius:6px;padding:6px 12px;font-size:.8rem;font-weight:700;cursor:pointer}}
.wcg{{display:grid;grid-template-columns:1fr;gap:8px}}
.wc-btn{{display:block;text-decoration:none;background:#eff6ff;border:1px solid #bfdbfe;color:#1d4ed8;font-weight:700;font-size:.88rem;padding:13px;border-radius:10px;text-align:center}}
.drow{{display:flex;justify-content:space-between;align-items:center;gap:6px;padding:6px 0;border-bottom:1px solid #f1f5f9}}.drow:last-child{{border:0;padding-bottom:0}}
.dl{{display:flex;align-items:center;gap:8px}}.dic{{font-size:1.3rem;width:24px;text-align:center}}.dl b{{font-size:.86rem}}.sub{{font-weight:400;color:#64748b;font-size:.75rem}}.dds{{font-size:.72rem;color:#475569;line-height:1.15}}
.rp{{background:#f1f5f9;color:#64748b;padding:1px 5px;border-radius:4px;font-size:.66rem}}.rp.on{{background:#e0f2fe;color:#0369a1;font-weight:600}}
.dm{{display:flex;gap:4px}}.mb{{background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:4px 10px;text-align:center;font-size:.86rem;min-width:96px}}.mb span{{display:block;font-size:.58rem;font-weight:700;color:#64748b;line-height:1.1;margin-bottom:1px}}
.c1{{color:#0284c7}}.c2{{color:#ea580c}}.ieri{{background:#f8fafc;padding:8px 10px;border-radius:8px;font-size:.84rem;margin-bottom:8px;border-left:3px solid #3b82f6}}
.score-grid{{display:flex;gap:8px}}.pill{{flex:1;background:#eff6ff;border-radius:8px;padding:7px;text-align:center}}.pill strong{{display:block;font-size:.72rem;color:#1e40af}}.pill span{{display:block;font-size:1.1rem;font-weight:800;color:#1d4ed8}}.pill small{{font-size:.65rem;color:#475569;display:block}}
</style></head><body><div class="c">{nav}
<div class="hero"><div class="hl"><div class="nic" id="ic">\U0001f324\ufe0f</div><div class="ntm" id="tp" data-val="{temp_reale_val}">{temp_reale_iniziale}</div><div><div class="hloc">{loc['nome']} \u2022 <span id="ds" style="font-weight:400">Live</span></div><div class="hsub"><span id="ol">{fonte_reale_txt}</span> <button class="rf-btn" onclick="caricaLive()">\u21bb</button></div></div></div>
<div class="hr"><div>Min <b>{ec_tmin_oggi}\u00b0</b> / Max <b>{ec_tmax_oggi}\u00b0</b> \u2022 UR <b><span id="ur">{ur_reale_iniziale}</span>%</b></div><div class="aff">{aff_t}</div></div></div>
{confronto_html}
{allerte_html}
<div class="card"><h2>\u23f1\ufe0f PROSSIME 24 ORE (ECMWF) <span class="muted">\U0001f7e2 Asciutto \u2022 \U0001f534 Pioggia</span></h2><div class="hs" id="ho">Caricamento...</div></div>
<div class="card"><h2>\U0001f4c5 PREVISIONE 7 GIORNI <span class="muted">ECMWF \u2022 Min/Max &amp; 0\u00b0C</span></h2><div class="hs">{giorni_html}</div></div>
{ai_html}

<details id="a1"><summary><span>\U0001f4e1 Radar Precipitazioni ({loc['nome']})</span><span class="hint">Apri \u25bc</span></summary><div class="ab">
<div id="rbox"><div id="rmap"></div><div class="rctrl"><div style="display:flex;gap:6px"><button class="rbtn" id="rbtn">\u23f8 Pausa</button><button class="rbtn" id="rfs" style="background:#0284c7">\u26f6 Tutto schermo</button></div><span id="rtm" style="font-size:.78rem;font-weight:700">Caricamento radar...</span></div></div>
</div></details>

<details id="a_wc"><summary><span>\U0001f4f7 Webcam {loc['nome']}</span><span class="hint">Apri \u25bc</span></summary><div class="ab">
<div class="wcg">{wc_html}</div>
</div></details>

<details id="a2"><summary><span>\U0001f4c8 Grafico 48h (ECMWF)</span><span class="hint">Apri \u25bc</span></summary><div class="ab">
<canvas id="ch" height="150"></canvas>
</div></details>

<details id="a_pag"><summary><span>\U0001f3c6 Pagella Modelli & Dati Ieri</span><span class="hint">Apri \u25bc</span></summary><div class="ab">
<div class="ieri"><b>Ieri ({ieri}/{ieri[5:7]}):</b> Min <b class="c1">{rtmin_txt}</b> / Max <b class="c2">{rtmax_txt}</b> \u2022 Pioggia: <b>{rrain_txt}</b></div>{pagella}
</div></details>

</div>
<script>
const locAlt = {loc['alt']};
const haRealeArpae = {ha_reale_js};
let rInit=false,rPlay=true;
document.getElementById('a_boll').addEventListener('toggle',e=>{{
  e.target.querySelector('.hint').textContent=e.target.open?'Chiudi \u25b2':'Apri \u25bc';
}});

document.getElementById('a1').addEventListener('toggle',e=>{{
  e.target.querySelector('.hint').textContent=e.target.open?'Chiudi \u25b2':'Apri \u25bc';
  if(!e.target.open)return;
  if(rInit){{setTimeout(()=>{{if(window._rmap)window._rmap.invalidateSize();}},100);return;}}
  rInit=true;
  const m=L.map('rmap',{{maxZoom:16,minZoom:5}}).setView([{lat},{lon}],10);
  window._rmap=m;
  const rbox=document.getElementById('rbox'),rfs=document.getElementById('rfs');
  const toggleFs=force=>{{
    const isFs=typeof force==='boolean'?force:!rbox.classList.contains('fs');
    rbox.classList.toggle('fs',isFs);
    document.body.style.overflow=isFs?'hidden':'';
    rfs.textContent=isFs?'\u2715 Chiudi':'\u26f6 Tutto schermo';
    setTimeout(()=>m.invalidateSize(),120);
  }};
  rfs.onclick=()=>toggleFs();
  document.addEventListener('keydown',ev=>{{if(ev.key==='Escape'&&rbox.classList.contains('fs'))toggleFs(false)}});
  L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',{{maxZoom:16}}).addTo(m);
  L.circleMarker([{lat},{lon}],{{radius:6,color:'#1e3a8a',fillColor:'#3b82f6',fillOpacity:.9}}).addTo(m);
  fetch('[https://api.rainviewer.com/public/weather-maps.json').then(r=](https://api.rainviewer.com/public/weather-maps.json').then(r=)>r.json()).then(d=>{{
    const fr=d.radar.past.slice(-10),ls=fr.map(f=>L.tileLayer(d.host+f.path+'/256/{{z}}/{{x}}/{{y}}/2/1_1.png',{{opacity:.65,maxNativeZoom:7,maxZoom:16}}));
    let k=0;const show=i=>{{ls.forEach((l,j)=>j===i?l.addTo(m):m.removeLayer(l));const t=new Date(fr[i].time*1000);document.getElementById('rtm').textContent='Ore '+String(t.getHours()).padStart(2,'0')+':'+String(t.getMinutes()).padStart(2,'0')}};
    show(0);setInterval(()=>{{if(rPlay){{k=(k+1)%ls.length;show(k)}}}},700);
    document.getElementById('rbtn').onclick=()=>{{rPlay=!rPlay;document.getElementById('rbtn').textContent=rPlay?'\u23f8 Pausa':'\u25b6 Play'}};
  }}).catch(()=>document.getElementById('rtm').textContent='Radar non disponibile');
}});

document.getElementById('a_wc').addEventListener('toggle',e=>{{
  e.target.querySelector('.hint').textContent=e.target.open?'Chiudi \u25b2':'Apri \u25bc';
}});

let cInit=false;
document.getElementById('a2').addEventListener('toggle',e=>{{
  e.target.querySelector('.hint').textContent=e.target.open?'Chiudi \u25b2':'Apri \u25bc';
  if(e.target.open&&!cInit){{
    cInit=true;
    new Chart(document.getElementById('ch'),{{
      type:'line',
      data:{{
        labels:{json.dumps([t.split("T")[1] for t in h["time"][:48]])},
        datasets:[
          {{label:'ECMWF \u00b0C',data:{json.dumps(h["temperature_2m_ecmwf_ifs025"][:48])},borderColor:'#2563eb',backgroundColor:'#2563eb',tension:.3,pointRadius:1.5,yAxisID:'y'}},
          {{type:'bar',label:'Pioggia mm',data:{json.dumps(prec_48)},backgroundColor:'rgba(14,165,233,0.38)',borderColor:'#0284c7',borderWidth:1,yAxisID:'y1'}}
        ]
      }},
      options:{{
        responsive:true,
        interaction:{{mode:'index',intersect:false}},
        scales:{{
          y:{{type:'linear',position:'left',title:{{display:true,text:'Temp \u00b0C'}}}},
          y1:{{type:'linear',position:'right',min:0,suggestedMax:5,grid:{{drawOnChartArea:false}},title:{{display:true,text:'mm'}}}}
        }}
      }}
    }});
  }}
}});

document.getElementById('a_pag').addEventListener('toggle',e=>{{
  e.target.querySelector('.hint').textContent=e.target.open?'Chiudi \u25b2':'Apri \u25bc';
}});

const mi=c=>c===0?['\u2600\ufe0f','Sereno']:[1,2].includes(c)?['\u26c5','Poco nuv.']:c===3?['\u2601\ufe0f','Nuvoloso']:[45,48].includes(c)?['\U0001f32b\ufe0f','Nebbia']:[51,53,55,56,57].includes(c)?['\U0001f326\ufe0f','Pioviggine']:[61,63,65,66,67,80,81,82].includes(c)?['\U0001f327\ufe0f','Pioggia']:[71,73,75,77,85,86].includes(c)?['\u2744\ufe0f','Neve']:[95,96,99].includes(c)?['\u26c8\ufe0f','Temporale']:['\U0001f324\ufe0f','Variabile'];
const windDir=deg=>{{if(deg===null||deg===undefined)return '';const dirs=['N','NE','E','SE','S','SO','O','NO'];return dirs[Math.round(deg/45)%8];}};

function caricaLive(){{
  const ts=Date.now();
  const uNow="{BASE_API}?latitude={lat}&longitude={lon}&elevation={loc['alt']}&current=temperature_2m,relative_humidity_2m,weather_code&models=best_match&timezone=Europe%2FRome&_="+ts;
  const uEc="{BASE_API}?latitude={lat}&longitude={lon}&elevation={loc['alt']}&hourly=temperature_2m,precipitation,weather_code,wind_speed_10m,wind_direction_10m&models=ecmwf_ifs025&forecast_days=2&timezone=Europe%2FRome&_="+ts;
  const uZt="{BASE_API}?latitude={lat}&longitude={lon}&hourly=freezing_level_height&models=gfs_seamless&forecast_days=2&timezone=Europe%2FRome&_="+ts;
  Promise.all([
    fetch(uNow).then(r=>{{if(!r.ok)throw new Error(r.status);return r.json();}}),
    fetch(uEc).then(r=>{{if(!r.ok)throw new Error(r.status);return r.json();}}),
    fetch(uZt).then(r=>r.ok?r.json():null).catch(()=>null)
  ]).then(([dNow, d, dZt])=>{{
    const c=dNow&&dNow.current?dNow.current:null;
    if(!c){{return;}}
    const info=mi(c.weather_code);
    document.getElementById('ic').textContent=info[0];
    document.getElementById('ds').textContent=info[1];
    if(!haRealeArpae){{
      const tpEl=document.getElementById('tp');
      tpEl.textContent=Math.round(c.temperature_2m*10)/10+'\u00b0';
      tpEl.dataset.val=c.temperature_2m;
      document.getElementById('ur').textContent=c.relative_humidity_2m;
      document.getElementById('ol').textContent='ore '+c.time.split('T')[1];
    }}
    const h=d.hourly||{{time:[]}};
    let s=(h.time||[]).findIndex(t=>t.startsWith(c.time.slice(0,13)));if(s<0)s=0;
    const wet=[51,53,55,56,57,61,63,65,66,67,71,73,75,77,80,81,82,85,86,95,96,99];let out='';
    const temps=h.temperature_2m_ecmwf_ifs025||h.temperature_2m||[];
    const precs=h.precipitation_ecmwf_ifs025||h.precipitation||[];
    const codes=h.weather_code_ecmwf_ifs025||h.weather_code||[];
    const winds=h.wind_speed_10m_ecmwf_ifs025||h.wind_speed_10m||[];
    const wdirs=h.wind_direction_10m_ecmwf_ifs025||h.wind_direction_10m||[];
    const zts=(dZt&&dZt.hourly&&(dZt.hourly.freezing_level_height_gfs_seamless||dZt.hourly.freezing_level_height))||[];
    for(let i=s;i<Math.min(s+24,(h.time||[]).length);i++){{
      const o=h.time[i].slice(11,16),g=(i>s&&o==='00:00')?h.time[i].slice(8,10)+'/'+h.time[i].slice(5,7):o;
      const cd=codes[i],pr=precs[i]||0,wn=Math.round(winds[i]||0),wd=windDir(wdirs[i]);
      const zt=(zts[i]!==null&&zts[i]!==undefined)?Math.round(zts[i]):null;
      const isSnow=(zt!==null && zt<=locAlt+150 && pr>0);
      const bg=(pr>0||wet.includes(cd))?'background:#fee2e2;border-color:#fca5a5':([0,1,2,3].includes(cd)&&wn<28?'background:#dcfce7;border-color:#86efac':'');
      const rainTxt=pr>0?(isSnow?'\u2744\ufe0f':'\U0001f4a7')+pr+'mm':'';
      const ztTxt=zt!==null?`0\u00b0:${{zt}}m`:'';
      out+=`<div class="hc" style="${{bg}}"><div class="ht">${{g}}</div><div class="hi">${{mi(cd)[0]}}</div><div class="htp">${{Math.round(temps[i])}}\u00b0</div><div class="hrn">${{rainTxt}}</div><div class="hzt">${{ztTxt}}</div><div class="hwd"><span class="w-arr" style="transform:rotate(${{(wdirs[i]||0)+180}}deg)">\u2191</span> <b>${{wn}}</b> <small>${{wd}}</small></div></div>`;
    }}
    document.getElementById('ho').innerHTML=out;
    {confronto_js}
  }}).catch(()=>{{}});
}}
caricaLive();
</script></body></html>"""
    with open(loc["file"], "w", encoding="utf-8") as f:
        f.write(html)
    print(f"OK {loc['file']}", flush=True)


if __name__ == "__main__":
    reali_arpae = scarica_reali_arpae()

    cache_modelli = {}
    if os.path.exists(CACHE_MODELLI_FILE):
        try:
            with open(CACHE_MODELLI_FILE, "r", encoding="utf-8") as f:
                cache_modelli = json.load(f)
        except Exception:
            cache_modelli = {}

    dati_modelli = {}
    for loc in LOCALITA:
        try:
            dati_modelli[loc["id"]] = scarica_modelli(loc["lat"], loc["lon"], loc["alt"])
            cache_modelli[loc["id"]] = dati_modelli[loc["id"]]
        except Exception as err:
            print(f"ATTENZIONE: uso cache per {loc['nome']} ({err})", flush=True)
            if loc["id"] in cache_modelli and isinstance(cache_modelli[loc["id"]], dict) and cache_modelli[loc["id"]].get("daily"):
                dati_modelli[loc["id"]] = cache_modelli[loc["id"]]
            else:
                raise RuntimeError(
                    f"Impossibile scaricare dati per {loc['nome']} e nessuna cache valida presente in {CACHE_MODELLI_FILE}"
                ) from err

    try:
        with open(CACHE_MODELLI_FILE, "w", encoding="utf-8") as f:
            json.dump(cache_modelli, f)
    except Exception:
        pass

    for loc in LOCALITA:
        crea_pagina(loc, dati_modelli, reali_arpae)
