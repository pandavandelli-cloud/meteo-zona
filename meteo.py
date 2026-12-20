from datetime import datetime
from zoneinfo import ZoneInfo
import json
import os
import socket
import time
import pandas as pd
import requests
import urllib3.util.connection as urllib3_cn
from google import genai

TZ = ZoneInfo("Europe/Rome")
BOLLETTINO_FILE = "bollettini_bigiornalieri.json"
CACHE_MODELLI_FILE = "modelli_cache.json"
REALI_FILE = "reali_live.json"
BASE_API = "https://" + "api.open-meteo.com/v1/forecast"
ENSEMBLE_API = "https://" + "ensemble-api.open-meteo.com/v1/ensemble"
ARPAE_API = "https://" + "simc.arpae.it/dext3r/api/v1/stations/latest"
HEADERS = {"User-Agent": "MeteoMultiZonaApp/5.1"}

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
            ("meteoblue \u2022 Webcam Scandiano", "https://" + "www.meteoblue.com/it/tempo/webcams/scandiano_italia_3166989"),
            ("Windy \u2022 Webcam & Mappa Scandiano", "https://" + "www.windy.com/it/-Webcam/Italia/Emilia-Romagna/Scandiano/webcams/1450284965?44.598,10.695,11"),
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
            ("meteoblue \u2022 Webcam Ca' Masera / Ponte Ercole", "https://" + "www.meteoblue.com/it/tempo/webcams/lama-mocogno_italia_3175208"),
            ("Appennino Modenese \u2022 Webcam Live", "https://" + "www.appenninomodenese.net/webcam/"),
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

    try:
        print("Scarico temperature reali da ARPAE...", flush=True)
        dati = get_with_retry(ARPAE_API, retries=2)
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


def scarica_spaghetti_850(lat=44.598, lon=10.695):
    """Scarica gli spaghetti 850 hPa (ECMWF EPS e GEFS) giorno per giorno (14 giorni) per Scandiano."""
    print("Scarico spaghetti 850 hPa (ECMWF EPS e GEFS) per Scandiano...", flush=True)
    out = {"labels": [], "ecmwf_members": [], "ecmwf_mean": [], "gefs_members": [], "gefs_mean": []}

    def elabora_modello(mod_name):
        params = {
            "latitude": lat,
            "longitude": lon,
            "hourly": "temperature_850hPa",
            "models": mod_name,
            "timezone": "Europe/Rome",
            "forecast_days": 14,
        }
        dati = get_with_retry(ENSEMBLE_API, params, retries=3)
        h = dati.get("hourly", {})
        times = h.get("time", [])
        if not times:
            return [], [], []

        giorni_unici = sorted(list({t[:10] for t in times}))
        labels = [datetime.strptime(g, "%Y-%m-%d").strftime("%d/%m") for g in giorni_unici]
        idx_per_giorno = {g: [i for i, t in enumerate(times) if t.startswith(g)] for g in giorni_unici}

        member_keys = [k for k in h.keys() if k.startswith("temperature_850hPa")]
        members_daily = []
        for mk in member_keys:
            vals = h[mk]
            serie = []
            for g in giorni_unici:
                day_vals = [vals[i] for i in idx_per_giorno[g] if i < len(vals) and vals[i] is not None]
                serie.append(round(sum(day_vals) / len(day_vals), 1) if day_vals else None)
            if any(v is not None for v in serie):
                members_daily.append(serie)

        mean_daily = []
        for d_idx in range(len(giorni_unici)):
            col = [m[d_idx] for m in members_daily if m[d_idx] is not None]
            mean_daily.append(round(sum(col) / len(col), 1) if col else None)

        return labels, members_daily, mean_daily

    try:
        lab_ec, mem_ec, mean_ec = elabora_modello("ecmwf_ifs025")
        out["labels"] = lab_ec
        out["ecmwf_members"] = mem_ec
        out["ecmwf_mean"] = mean_ec
        time.sleep(0.5)
    except Exception as e:
        print(f"Errore spaghetti ECMWF EPS: {e}", flush=True)

    try:
        lab_gfs, mem_gfs, mean_gfs = elabora_modello("gfs025")
        if not out["labels"]:
            out["labels"] = lab_gfs
        out["gefs_members"] = mem_gfs
        out["gefs_mean"] = mean_gfs
    except Exception as e:
        print(f"Errore spaghetti GEFS: {e}", flush=True)

    return out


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
            pe = [x for x in (h.get("pressure_
