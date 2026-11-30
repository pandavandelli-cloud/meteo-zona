from datetime import datetime, timedelta
import json
import os
import time
import pandas as pd
import requests
from google import genai

STORICO_FILE = "storico_meteo.csv"
BASE_API = "https://" + "api.open-meteo.com" + "/v1/forecast"
HEADERS = {"User-Agent": "MeteoMultiZonaApp/1.0"}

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
        "webcam_url": "https://" + "www.reggioemiliameteo.it/webcam-scandiano.php",
        "webcam_rete": "ReggioEmiliaMeteo • Scandiano & Pedecollina",
        "webcam_imgs": [
            {
                "nome": "Scandiano Centro / Rocca",
                "img": "https://" + "www.reggioemiliameteo.it/webcam/scandiano/current.jpg",
            },
            {
                "nome": "Albinea / Colline Reggiane",
                "img": "https://" + "www.reggioemiliameteo.it/webcam/albinea/current.jpg",
            },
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
        "webcam_url": "https://" + "www.emiliaromagnacams.com/modena/lama-mocogno",
        "webcam_rete": "EmiliaRomagnaMeteo • Lama Mocogno & Crinale",
        "webcam_imgs": [
            {
                "nome": "Lama Mocogno (840 m)",
                "img": "https://" + "www.emiliaromagnacams.com/webcam/lamamocogno/current.jpg",
            },
            {
                "nome": "Passo del Lupo / Cimone",
                "img": "https://" + "www.emiliaromagnacams.com/webcam/passodellupo/current.jpg",
            },
        ],
    },
]

GIORNI_SETTIMANA = [
    "Lunedì",
    "Martedì",
    "Mercoledì",
    "Giovedì",
    "Venerdì",
    "Sabato",
    "Domenica",
]


def scarica_modello(lat, lon, modello, con_barica=False):
  """Scarica un singolo modello alla volta con timeout ampio e retry."""
  campi_orari = ["temperature_2m"]
  if con_barica:
    campi_orari.extend(["pressure_msl", "geopotential_height_500hPa"])

  params = {
      "latitude": lat,
      "longitude": lon,
      "daily": [
          "weather_code",
          "temperature_2m_max",
          "temperature_2m_min",
          "precipitation_sum",
      ],
      "hourly": campi_orari,
      "models": modello,
      "timezone": "Europe/Rome",
      "forecast_days": 5,
  }
  for i in range(4):
    try:
      r = requests.get(BASE_API, params=params, headers=HEADERS, timeout=60)
      r.raise_for_status()
      return r.json()
    except requests.exceptions.RequestException as e:
      print(f"Modello {modello} ({lat},{lon}) - tentativo {i + 1}/4 fallito ({e})")
      if i == 3:
        raise
      time.sleep(5)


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


def genera_scheda_sinottica(loc, res_ecmwf, res_gfs, res_icon):
  """Chiama Gemini API con 3 tentativi per generare analisi tecnica e riassunto pratico."""
  api_key = os.environ.get("GEMINI_API_KEY")
  if not api_key:
    print("Avviso: GEMINI_API_KEY non trovata, salto scheda AI.")
    return ""

  d_e, d_g, d_i = res_ecmwf["daily"], res_gfs["daily"], res_icon["daily"]
  righe_dati = []

  for idx in range(5):
    dt_str = d_e["time"][idx]
    h_start, h_end = idx * 24, (idx + 1) * 24

    p_g = [x for x in res_gfs["hourly"].get("pressure_msl", [])[h_start:h_end] if x is not None]
    z_g = [x for x in res_gfs["hourly"].get("geopotential_height_500hPa", [])[h_start:h_end] if x is not None]

    press_str = ""
    if p_g:
      press_str += f" | Pressione suolo: {round(sum(p_g)/len(p_g))} hPa"
    if z_g:
      press_str += f" | Z500: {round(sum(z_g)/len(z_g))} m"

    righe_dati.append(
        f"- {dt_str}: "
        f"ECMWF {d_e['temperature_2m_min'][idx]}°/{d_e['temperature_2m_max'][idx]}° (precip. {d_e['precipitation_sum'][idx]}mm), "
        f"GFS {d_g['temperature_2m_min'][idx]}°/{d_g['temperature_2m_max'][idx]}° (precip. {d_g['precipitation_sum'][idx]}mm), "
        f"ICON {d_i['temperature_2m_min'][idx]}°/{d_i['temperature_2m_max'][idx]}° (precip. {d_i['precipitation_sum'][idx]}mm)"
        f"{press_str}"
    )

  sintesi_numeri = "\n".join(righe_dati)
  ora_agg = datetime.now().strftime("%d/%m %H:%M")

  prompt = f"""
  Sei un meteorologo esperto. Analizza questi dati appena estratti dai modelli ECMWF, GFS e ICON per {loc['contesto_ai']} nei prossimi 5 giorni:

  {sintesi_numeri}

  Scrivi un bollettino conciso, curato e chiaro in italiano strutturato in due brevi paragrafi:
  1. <p style="margin:0 0 8px 0;"><strong>Analisi tecnica:</strong> confronto sintetico tra ECMWF, GFS e ICON (andamento della pressione e del geopotenziale a 500 hPa, tenuta dell'alta pressione vs eventuali saccature o ingressi freddi).</p>
  2. <p style="margin:0; background:#f8fafc; padding:8px 10px; border-radius:8px;"><strong>In parole povere, che tempo farà?</strong> traduzione pratica giorno per giorno per {loc['nome']} ({loc['focus_ai']}).</p>

  Regole RIGIDE:
  - Restituisci SOLO i due tag <p> HTML richiesti, senza ```html o markdown.
  - Massimo 115 parole totali.
  """

  client = genai.Client(api_key=api_key)
  for tentativo in range(3):
    try:
      response = client.models.generate_content(
          model="gemini-3.8-flash",
          contents=prompt,
      )
      testo_html = response.text.replace("```html", "").replace("```", "").strip()
      return f"""
      <div class="card" style="border-left: 4px solid #1e3a8a;">
          <h2>🧭 ANALISI SINOTTICA & TENDENZA <span style="font-size:0.75rem; font-weight:normal; color:#64748b;">Agg. {ora_agg}</span></h2>
          <div style="font-size: 0.85rem; line-height: 1.5; color: #334155;">
              {testo_html}
          </div>
      </div>
      """
    except Exception as e:
      print(f"Tentativo AI {loc['nome']} {tentativo + 1}/3 fallito ({e})")
      if tentativo < 2:
        time.sleep(4)

  print(f"Avviso: commento AI per {loc['nome']} saltato dopo 3 tentativi.")
  return ""


def aggiorna_storico(loc_id, oggi, ieri, d_ecmwf, d_gfs, d_icon, reale_tmax):
  """Gestisce lo storico separato per ciascuna località."""
  colonne = [
      "localita",
      "data_previsione",
      "target_data",
      "ecmwf_tmax",
      "gfs_tmax",
      "icon_tmax",
      "ecmwf_pioggia",
      "gfs_pioggia",
      "icon_pioggia",
      "reale_tmax",
  ]
  nuova_riga = {
      "localita": loc_id,
      "data_previsione": oggi,
      "target_data": d_ecmwf["time"][1],
      "ecmwf_tmax": d_ecmwf["temperature_2m_max"][1],
      "gfs_tmax": d_gfs["temperature_2m_max"][1],
      "icon_tmax": d_icon["temperature_2m_max"][1],
      "ecmwf_pioggia": d_ecmwf["precipitation_sum"][1],
      "gfs_pioggia": d_gfs["precipitation_sum"][1],
      "icon_pioggia": d_icon["precipitation_sum"][1],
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

  verificati = df_storico[(df_storico["localita"] == loc_id)].dropna(subset=["reale_tmax"])
  if len(verificati) > 0:
    err_ecmwf = (verificati["ecmwf_tmax"] - verificati["reale_tmax"]).abs().mean()
    err_gfs = (verificati["gfs_tmax"] - verificati["reale_tmax"]).abs().mean()
    err_icon = (verificati["icon_tmax"] - verificati["reale_tmax"]).abs().mean()
    score_ecmwf = max(0, round(100 - (err_ecmwf * 10)))
    score_gfs = max(0, round(100 - (err_gfs * 10)))
    score_icon = max(0, round(100 - (err_icon * 10)))
    return f"""
      <div class='score-grid'>
          <div class='score-pill'><strong>ECMWF</strong><span>{score_ecmwf}%</span><small>err. {err_ecmwf:.1f}°C</small></div>
          <div class='score-pill'><strong>ICON</strong><span>{score_icon}%</span><small>err. {err_icon:.1f}°C</small></div>
          <div class='score-pill'><strong>GFS</strong><span>{score_gfs}%</span><small>err. {err_gfs:.1f}°C</small></div>
      </div>
      """
  return "<p style='margin:0; color:#475569;'>Raccolta dati avviata oggi per questa località. La pagella comparirà da domani!</p>"


def genera_pagina(loc):
  print(f"--- Elaborazione {loc['nome']} ---")
  lat, lon = loc["lat"], loc["lon"]

  res_ecmwf = scarica_modello(lat, lon, "ecmwf_ifs025", con_barica=False)
  time.sleep(1)
  res_gfs = scarica_modello(lat, lon, "gfs_seamless", con_barica=True)
  time.sleep(1)
  res_icon = scarica_modello(lat, lon, "icon_seamless", con_barica=False)

  d_ecmwf = res_ecmwf["daily"]
  d_gfs = res_gfs["daily"]
  d_icon = res_icon["daily"]

  scheda_sinottica_html = genera_scheda_sinottica(loc, res_ecmwf, res_gfs, res_icon)

  ieri = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
  oggi = datetime.now().strftime("%Y-%m-%d")

  params_past = {
      "latitude": lat,
      "longitude": lon,
      "daily": ["temperature_2m_max", "temperature_2m_min", "precipitation_sum"],
      "past_days": 2,
      "forecast_days": 1,
      "models": "best_match",
      "timezone": "Europe/Rome",
  }
  res_p = requests.get(BASE_API, params=params_past, headers=HEADERS, timeout=60).json()
  idx_ieri = res_p["daily"]["time"].index(ieri)
  reale_tmax = res_p["daily"]["temperature_2m_max"][idx_ieri]
  reale_tmin = res_p["daily"]["temperature_2m_min"][idx_ieri]
  reale_pioggia = res_p["daily"]["precipitation_sum"][idx_ieri]

  testo_classifica = aggiorna_storico(loc["id"], oggi, ieri, d_ecmwf, d_gfs, d_icon, reale_tmax)

  tmax_oggi = [d_ecmwf["temperature_2m_max"][0], d_gfs["temperature_2m_max"][0], d_icon["temperature_2m_max"][0]]
  tmin_oggi = [d_ecmwf["temperature_2m_min"][0], d_gfs["temperature_2m_min"][0], d_icon["temperature_2m_min"][0]]
  spread = max(tmax_oggi) - min(tmax_oggi)

  if spread <= 1.2:
    aff_testo = "🟢 Alta affidabilità (Modelli concordi)"
    aff_bg = "rgba(34, 197, 94, 0.25)"
  elif spread <= 2.5:
    aff_testo = "🟡 Media affidabilità (Leggere differenze)"
    aff_bg = "rgba(234, 179, 8, 0.3)"
  else:
    aff_testo = "🔴 Bassa affidabilità (Modelli distanti)"
    aff_bg = "rgba(239, 68, 68, 0.3)"

  ore_48 = [t.split("T")[1] for t in res_ecmwf["hourly"]["time"][:48]]
  ecmwf_48 = res_ecmwf["hourly"]["temperature_2m"][:48]
  gfs_48 = res_gfs["hourly"]["temperature_2m"][:48]
  icon_48 = res_icon["hourly"]["temperature_2m"][:48]

  cards_giorni = ""
  for i in range(5):
    titolo_g = formatta_giorno(d_ecmwf["time"][i], i)
    icona_g, desc_g = info_meteo(d_ecmwf["weather_code"][i])
    e_min, e_max = d_ecmwf["temperature_2m_min"][i], d_ecmwf["temperature_2m_max"][i]
    g_min, g_max = d_gfs["temperature_2m_min"][i], d_gfs["temperature_2m_max"][i]
    i_min, i_max = d_icon["temperature_2m_min"][i], d_icon["temperature_2m_max"][i]

    pioggia_m = round((d_ecmwf["precipitation_sum"][i] + d_gfs["precipitation_sum"][i] + d_icon["precipitation_sum"][i]) / 3, 1)
    badge_pioggia = f"<span class='rain-pill active'>💧 {pioggia_m} mm</span>" if pioggia_m > 0 else "<span class='rain-pill'>Asciutto</span>"

    cards_giorni += f"""
      <div class="day-row">
          <div class="day-left">
              <div class="day-icon">{icona_g}</div>
              <div>
                  <div class="day-name">{titolo_g}</div>
                  <div class="day-desc">{desc_g} • {badge_pioggia}</div>
              </div>
          </div>
          <div class="day-models">
              <div class="mod-box"><span class="mod-lbl">ECMWF</span><span class="t-min">{e_min}°</span> / <span class="t-max">{e_max}°</span></div>
              <div class="mod-box"><span class="mod-lbl">GFS</span><span class="t-min">{g_min}°</span> / <span class="t-max">{g_max}°</span></div>
              <div class="mod-box"><span class="mod-lbl">ICON</span><span class="t-min">{i_min}°</span> / <span class="t-max">{i_max}°</span></div>
          </div>
      </div>
      """

  # Griglia Webcam Live con caricamento on-demand
  webcam_cards = ""
  for wc in loc["webcam_imgs"]:
    webcam_cards += f"""
      <div class="wc-box">
          <div class="wc-label">{wc['nome']}</div>
          <a href="{loc['webcam_url']}" target="_blank" rel="noopener">
              <img class="wc-img" data-src="{wc['img']}" alt="{wc['nome']}" onerror="this.style.display='none'; this.nextElementSibling.style.display='flex';">
              <div class="wc-fallback" style="display:none;">📷 Apri diretta {wc['nome']} ↗</div>
          </a>
      </div>
      """

  # Barra di navigazione tra le pagine
  nav_html = "<div class='nav-bar'>"
  for item in LOCALITA:
    attiva = "active" if item["id"] == loc["id"] else ""
    nav_html += f"<a href='{item['file_html']}' class='nav-tab {attiva}'>{item['icona_titolo']} {item['nome']}</a>"
  nav_html += "</div>"

  svg_ns = "http://" + "www.w3.org" + "/2000/svg"
  chart_js_url = "https://" + "cdn.jsdelivr.net" + "/npm/chart.js"
  leaflet_css_url = "https://" + "unpkg.com" + "/leaflet@1.9.4/dist/leaflet.css"
  leaflet_js_url = "https://" + "unpkg.com" + "/leaflet@1.9.4/dist/leaflet.js"
  rainviewer_api = "https://" + "api.rainviewer.com" + "/public/weather-maps.json"
  osm_tiles = "https://" + "{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
  icona_app_svg = f"data:image/svg+xml,%3Csvg xmlns='{svg_ns}' viewBox='0 0 180 180'%3E%3Crect width='180' height='180' rx='40' fill='%231e3a8a'/%3E%3Ccircle cx='70' cy='72' r='30' fill='%23facc15'/%3E%3Cpath d='M125 125H62c-15 0-27-11-27-26 0-13 10-24 23-26 5-16 20-27 37-27 21 0 38 17 38 38 0 2 0 4-1 6 11 3 19 13 19 25 0 14-12 26-26 26z' fill='%23ffffff'/%3E%3C/svg%3E"

  html_content = f"""<!DOCTYPE html>
<html lang="it">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
    <meta name="apple-mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
    <meta name="apple-mobile-web-app-title" content="Meteo Zona">
    <meta name="mobile-web-app-capable" content="yes">
    <meta name="theme-color" content="#1e3a8a">
    <link rel="apple-touch-icon" href="{icona_app_svg}">
    <link rel="icon" type="image/svg+xml" href="{icona_app_svg}">
    <title>Meteo {loc['nome']}</title>
    <link rel="stylesheet" href="{leaflet_css_url}" />
    <script src="{leaflet_js_url}"></script>
    <script src="{chart_js_url}"></script>
    <style>
        * {{ box-sizing: border-box; }}
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #eef2f6; color: #1e293b; margin: 0; padding: 12px; padding-top: env(safe-area-inset-top, 12px); }}
        .container {{ max-width: 820px; margin: 0 auto; }}

        /* Barra navigazione località */
        .nav-bar {{ display: flex; gap: 8px; margin-bottom: 12px; background: #dde4ee; padding: 4px; border-radius: 12px; }}
        .nav-tab {{ flex: 1; text-align: center; text-decoration: none; padding: 8px 10px; border-radius: 9px; font-size: 0.86rem; font-weight: 700; color: #475569; transition: all 0.2s; }}
        .nav-tab.active {{ background: #ffffff; color: #1e3a8a; box-shadow: 0 2px 6px rgba(0,0,0,0.08); }}

        /* Intestazione Hero compatta */
        .hero {{ background: linear-gradient(135deg, #1e3a8a 0%, #3b82f6 100%); color: white; border-radius: 16px; padding: 14px 18px; margin-bottom: 14px; box-shadow: 0 6px 14px -4px rgba(30, 58, 138, 0.25); }}
        .hero-top {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; border-bottom: 1px solid rgba(255,255,255,0.15); padding-bottom: 8px; }}
        .hero h1 {{ margin: 0; font-size: 1.1rem; letter-spacing: 0.3px; }}
        .hero-time {{ font-size: 0.75rem; opacity: 0.85; }}
        .live-badge {{ background: rgba(255,255,255,0.2); padding: 2px 8px; border-radius: 99px; font-size: 0.7rem; font-weight: 600; }}
        
        .hero-main {{ display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; margin-top: 10px; }}
        .now-temp-box {{ display: flex; align-items: center; gap: 10px; }}
        .now-icon {{ font-size: 2.2rem; line-height: 1; }}
        .now-temp {{ font-size: 2rem; font-weight: 800; line-height: 1; }}
        .now-desc {{ font-size: 0.88rem; opacity: 0.95; margin-top: 2px; }}
        .hero-stats {{ background: rgba(255,255,255,0.12); padding: 8px 12px; border-radius: 10px; font-size: 0.8rem; line-height: 1.4; }}
        .aff-pill {{ display: inline-block; background: {aff_bg}; padding: 2px 8px; border-radius: 6px; font-weight: 600; margin-top: 3px; font-size: 0.75rem; }}

        /* Schede generali */
        .card {{ background: white; border-radius: 16px; padding: 16px; margin-bottom: 14px; box-shadow: 0 2px 8px rgba(0,0,0,0.04); }}
        .card h2 {{ margin: 0 0 12px; font-size: 1rem; color: #334155; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px; }}

        /* Fisarmoniche (details / summary) */
        details.accordion {{ background: white; border-radius: 16px; margin-bottom: 12px; box-shadow: 0 2px 8px rgba(0,0,0,0.04); overflow: hidden; }}
        details.accordion summary {{ list-style: none; padding: 14px 16px; font-size: 0.96rem; font-weight: 700; color: #1e3a8a; cursor: pointer; display: flex; align-items: center; justify-content: space-between; user-select: none; }}
        details.accordion summary::-webkit-details-marker {{ display: none; }}
        details.accordion summary .acc-hint {{ font-size: 0.74rem; font-weight: 500; color: #64748b; background: #f1f5f9; padding: 3px 9px; border-radius: 99px; }}
        details.accordion[open] summary {{ border-bottom: 1px solid #f1f5f9; background: #f8fafc; }}
        details.accordion[open] summary .acc-hint {{ background: #dbeafe; color: #1e40af; }}
        .acc-body {{ padding: 14px 16px; }}
        .sub-title {{ font-size: 0.84rem; font-weight: 700; color: #475569; margin: 0 0 8px; display: flex; justify-content: space-between; align-items: center; }}

        /* Scorrimento orario stile app */
        .hourly-scroll {{ display: flex; gap: 8px; overflow-x: auto; padding-bottom: 6px; scrollbar-width: thin; }}
        .hour-card {{ min-width: 72px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px; padding: 8px 4px; text-align: center; flex-shrink: 0; }}
        .hour-time {{ font-size: 0.78rem; font-weight: 700; color: #475569; }}
        .hour-icon {{ font-size: 1.35rem; margin: 4px 0; }}
        .hour-temp {{ font-size: 1rem; font-weight: 800; color: #0f172a; }}
        .hour-rain {{ font-size: 0.7rem; color: #0284c7; font-weight: 600; margin-top: 3px; min-height: 13px; }}
        .hour-wind {{ font-size: 0.68rem; color: #64748b; margin-top: 2px; }}

        /* Radar interattivo Leaflet + RainViewer */
        #radar-map {{ width: 100%; height: 290px; border-radius: 12px; background: #e2e8f0; z-index: 1; }}
        .radar-ctrl {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 8px; margin-bottom: 16px; background: #f8fafc; padding: 6px 10px; border-radius: 10px; border: 1px solid #e2e8f0; }}
        .radar-btn {{ background: #1e3a8a; color: white; border: none; border-radius: 7px; padding: 5px 10px; font-size: 0.78rem; font-weight: 700; cursor: pointer; }}
        .radar-time {{ font-size: 0.8rem; font-weight: 700; color: #334155; }}

        /* Webcam live */
        .wc-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 10px; }}
        .wc-box {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px; overflow: hidden; }}
        .wc-label {{ font-size: 0.78rem; font-weight: 700; color: #334155; padding: 6px 10px; background: #f1f5f9; }}
        .wc-img {{ width: 100%; height: 175px; object-fit: cover; display: block; }}
        .wc-fallback {{ height: 95px; align-items: center; justify-content: center; background: #eff6ff; color: #1d4ed8; font-weight: 700; font-size: 0.85rem; padding: 12px; text-align: center; }}
        .wc-box a {{ text-decoration: none; }}
        .wc-link-btn {{ display: inline-block; margin-top: 10px; font-size: 0.8rem; font-weight: 600; color: #1d4ed8; text-decoration: none; }}

        /* Lista 5 giorni friendly */
        .day-row {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; padding: 10px 0; border-bottom: 1px solid #f1f5f9; }}
        .day-row:last-child {{ border-bottom: none; padding-bottom: 0; }}
        .day-left {{ display: flex; align-items: center; gap: 10px; min-width: 185px; }}
        .day-icon {{ font-size: 1.8rem; width: 34px; text-align: center; }}
        .day-name {{ font-weight: 700; font-size: 0.95rem; color: #0f172a; }}
        .sub-date {{ font-weight: 400; color: #64748b; font-size: 0.82rem; }}
        .day-desc {{ font-size: 0.8rem; color: #475569; margin-top: 2px; }}
        .rain-pill {{ background: #f1f5f9; color: #64748b; padding: 2px 6px; border-radius: 6px; font-size: 0.72rem; }}
        .rain-pill.active {{ background: #e0f2fe; color: #0369a1; font-weight: 600; }}

        .day-models {{ display: flex; gap: 6px; flex-wrap: wrap; }}
        .mod-box {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 5px 8px; text-align: center; font-size: 0.82rem; min-width: 78px; }}
        .mod-lbl {{ display: block; font-size: 0.65rem; font-weight: 700; color: #64748b; letter-spacing: 0.4px; margin-bottom: 1px; }}
        .t-min {{ color: #0284c7; font-weight: 700; }}
        .t-max {{ color: #ea580c; font-weight: 700; }}

        /* Pagella precisione */
        .ieri-box {{ background: #f8fafc; padding: 10px 12px; border-radius: 10px; font-size: 0.88rem; margin-bottom: 10px; border-left: 4px solid #3b82f6; }}
        .score-grid {{ display: flex; gap: 8px; flex-wrap: wrap; }}
        .score-pill {{ flex: 1; min-width: 85px; background: #eff6ff; border-radius: 10px; padding: 8px; text-align: center; }}
        .score-pill strong {{ display: block; font-size: 0.72rem; color: #1e40af; }}
        .score-pill span {{ display: block; font-size: 1.2rem; font-weight: 800; color: #1d4ed8; margin: 2px 0; }}
        .score-pill small {{ font-size: 0.72rem; color: #475569; }}
    </style>
</head>
<body>
<div class="container">

    {nav_html}

    <div class="hero">
        <div class="hero-top">
            <div>
                <h1>{loc['icona_titolo']} {loc['nome']} <span class="hero-time">• Modelli {datetime.now().strftime("%d/%m %H:%M")} • <span id="ora-live">aggiornamento...</span></span></h1>
            </div>
            <div class="live-badge">● LIVE</div>
        </div>
        <div class="hero-main">
            <div class="now-temp-box">
                <div class="now-icon" id="icon-live">🌤️</div>
                <div>
                    <div class="now-temp" id="temp-live">--°</div>
                    <div class="now-desc" id="tempo-live">Caricamento...</div>
                </div>
            </div>
            <div class="hero-stats">
                <div>Oggi: <strong>Min {round(sum(tmin_oggi)/3, 1)}°</strong> / <strong>Max {round(sum(tmax_oggi)/3, 1)}°</strong> • Umidità: <strong><span id="umidita-live">--</span>%</strong></div>
                <div class="aff-pill">{aff_testo}</div>
            </div>
        </div>
    </div>

    {scheda_sinottica_html}

    <div class="card">
        <h2>⏱️ PROSSIME 24 ORE <span style="font-size:0.72rem; font-weight:normal; color:#64748b;">🟢 Asciutto • 🔴 Pioggia</span></h2>
        <div class="hourly-scroll" id="fascia-oraria">
            <div style="padding:10px; color:#64748b; font-size:0.9rem;">Caricamento ore...</div>
        </div>
    </div>

    <div class="card">
        <h2>📅 PREVISIONE 5 GIORNI <span style="font-size:0.75rem; font-weight:normal; color:#64748b;">(Min / Max per modello)</span></h2>
        {cards_giorni}
    </div>

    <!-- FISARMONICA 1: RADAR INTERATTIVO & WEBCAM -->
    <details class="accordion" id="acc-live">
        <summary>
            <span>📡 Radar Precipitazioni & 📷 Webcam Live</span>
            <span class="acc-hint">Tocca per aprire</span>
        </summary>
        <div class="acc-body">
            <div class="sub-title">
                <span>📡 Radar animato (ultimi 90 minuti)</span>
                <span style="font-size:0.72rem; font-weight:normal; color:#64748b;">RainViewer Live</span>
            </div>
            <div id="radar-map"></div>
            <div class="radar-ctrl">
                <button class="radar-btn" id="radar-toggle">⏸ Pausa</button>
                <span class="radar-time" id="radar-timestamp">Caricamento radar...</span>
            </div>

            <div class="sub-title">📷 Webcam in diretta ({loc['webcam_rete']})</div>
            <div class="wc-grid">
                {webcam_cards}
            </div>
            <a class="wc-link-btn" href="{loc['webcam_url']}" target="_blank" rel="noopener">Apri tutte le webcam e i dati stazione live ↗</a>
        </div>
    </details>

    <!-- FISARMONICA 2: GRAFICO 48 ORE & STORICO PRECISIONE -->
    <details class="accordion" id="acc-stats">
        <summary>
            <span>📈 Grafico 48 Ore & 🏆 Pagella Modelli</span>
            <span class="acc-hint">Tocca per aprire</span>
        </summary>
        <div class="acc-body">
            <div class="sub-title">📈 Confronto temperature orarie (48 ore)</div>
            <canvas id="meteoChart" height="140" style="margin-bottom:16px;"></canvas>

            <div class="sub-title">🏆 Chi ci ha preso di più? (Storico Zona)</div>
            <div class="ieri-box">
                <strong>Consuntivo reale di ieri ({ieri}/{ieri[5:7]}):</strong> Min <span class="t-min">{reale_tmin}°C</span> / Max <span class="t-max">{reale_tmax}°C</span> • Precip.: <strong>{reale_pioggia} mm</strong>
            </div>
            {testo_classifica}
        </div>
    </details>

</div>

<script>
    // Inizializza mappa Radar Leaflet + RainViewer API all'apertura della fisarmonica
    let radarInizializzato = false;
    let radarPlaying = true;
    let radarTimer = null;

    function avviaRadar() {{
        if (radarInizializzato) return;
        radarInizializzato = true;

        const map = L.map('radar-map').setView([{lat}, {lon}], 8);
        L.tileLayer('{osm_tiles}', {{
            attribution: '© OpenStreetMap'
        }}).addTo(map);

        L.circleMarker([{lat}, {lon}], {{
            radius: 6,
            color: '#1e3a8a',
            fillColor: '#3b82f6',
            fillOpacity: 0.9
        }}).addTo(map).bindPopup("{loc['nome']}");

        fetch('{rainviewer_api}')
            .then(r => r.json())
            .then(apiData => {{
                const host = apiData.host;
                const frames = apiData.radar.past.slice(-10);
                const layers = frames.map(f =>
                    L.tileLayer(host + f.path + '/256/{{z}}/{{x}}/{{y}}/2/1_1.png', {{
                        opacity: 0.65,
                        zIndex: 10
                    }})
                );

                let idx = 0;
                function mostraFrame(i) {{
                    layers.forEach((l, j) => {{
                        if (j === i) {{
                            if (!map.hasLayer(l)) l.addTo(map);
                        }} else {{
                            if (map.hasLayer(l)) map.removeLayer(l);
                        }}
                    }});
                    const dt = new Date(frames[i].time * 1000);
                    const hh = String(dt.getHours()).padStart(2, '0');
                    const mm = String(dt.getMinutes()).padStart(2, '0');
                    document.getElementById('radar-timestamp').textContent = "Ore " + hh + ":" + mm;
                }}

                mostraFrame(0);
                radarTimer = setInterval(() => {{
                    if (radarPlaying) {{
                        idx = (idx + 1) % layers.length;
                        mostraFrame(idx);
                    }}
                }}, 700);

                document.getElementById('radar-toggle').addEventListener('click', () => {{
                    radarPlaying = !radarPlaying;
                    document.getElementById('radar-toggle').textContent = radarPlaying ? '⏸ Pausa' : '▶ Play';
                }});
            }})
            .catch(() => {{
                document.getElementById('radar-timestamp').textContent = "Dati radar temporaneamente non disponibili";
            }});
    }}

    const accLive = document.getElementById('acc-live');
    accLive.addEventListener('toggle', () => {{
        const hint = accLive.querySelector('.acc-hint');
        hint.textContent = accLive.open ? 'Chiudi ▲' : 'Tocca per aprire';
        if (accLive.open) {{
            avviaRadar();
            accLive.querySelectorAll('.wc-img').forEach(img => {{
                if (!img.src) img.src = img.dataset.src + "?t=" + Date.now();
            }});
        }}
    }});

    // Disegna il grafico solo quando apri la seconda fisarmonica
    const accStats = document.getElementById('acc-stats');
    let chartCreato = false;
    accStats.addEventListener('toggle', () => {{
        const hint = accStats.querySelector('.acc-hint');
        hint.textContent = accStats.open ? 'Chiudi ▲' : 'Tocca per aprire';
        if (accStats.open && !chartCreato) {{
            chartCreato = true;
            const ctx = document.getElementById('meteoChart').getContext('2d');
            new Chart(ctx, {{
                type: 'line',
                data: {{
                    labels: {json.dumps(ore_48)},
                    datasets: [
                        {{ label: 'ECMWF', data: {json.dumps(ecmwf_48)}, borderColor: '#2563eb', backgroundColor: 'rgba(37,99,235,0.08)', fill: true, tension: 0.35, pointRadius: 1 }},
                        {{ label: 'GFS', data: {json.dumps(gfs_48)}, borderColor: '#ea580c', tension: 0.35, pointRadius: 1 }},
                        {{ label: 'ICON', data: {json.dumps(icon_48)}, borderColor: '#16a34a', tension: 0.35, pointRadius: 1 }}
                    ]
                }},
                options: {{ responsive: true, interaction: {{ mode: 'index', intersect: false }} }}
            }});
        }}
    }});

    function getMeteoInfo(c) {{
        if (c === 0) return {{ icon: "☀️", text: "Sereno" }};
        if (c === 1 || c === 2) return {{ icon: "⛅", text: "Poco nuvoloso" }};
        if (c === 3) return {{ icon: "☁️", text: "Nuvoloso" }};
        if (c === 45 || c === 48) return {{ icon: "🌫️", text: "Nebbia" }};
        if ([51,53,55,56,57].includes(c)) return {{ icon: "🌦️", text: "Pioviggine" }};
        if ([61,63,65,66,67,80,81,82].includes(c)) return {{ icon: "🌧️", text: "Pioggia" }};
        if ([71,73,75,77,85,86].includes(c)) return {{ icon: "❄️", text: "Neve" }};
        if ([95,96,99].includes(c)) return {{ icon: "⛈️", text: "Temporale" }};
        return {{ icon: "🌤️", text: "Variabile" }};
    }}

    fetch("{BASE_API}?latitude={lat}&longitude={lon}&current=temperature_2m,relative_humidity_2m,weather_code&hourly=temperature_2m,precipitation,weather_code,wind_speed_10m&forecast_days=2&timezone=Europe%2FRome")
        .then(r => r.json())
        .then(data => {{
            const cur = data.current;
            const infoCur = getMeteoInfo(cur.weather_code);
            document.getElementById("temp-live").textContent = Math.round(cur.temperature_2m * 10) / 10 + "°";
            document.getElementById("icon-live").textContent = infoCur.icon;
            document.getElementById("tempo-live").textContent = infoCur.text;
            document.getElementById("umidita-live").textContent = cur.relative_humidity_2m;
            document.getElementById("ora-live").textContent = "rilevato alle " + cur.time.split("T")[1];

            const h = data.hourly;
            const oraAttualeStr = cur.time.slice(0, 13);
            let idxStart = h.time.findIndex(t => t.startsWith(oraAttualeStr));
            if (idxStart === -1) idxStart = 0;

            const codiciPioggia = [51,53,55,56,57,61,63,65,66,67,71,73,75,77,80,81,82,85,86,95,96,99];
            let cardsHtml = "";
            for (let i = idxStart; i < Math.min(idxStart + 24, h.time.length); i++) {{
                const ora = h.time[i].slice(11, 16);
                const giorno = (i > idxStart && ora === "00:00") ? h.time[i].slice(8, 10) + "/" + h.time[i].slice(5, 7) : ora;
                const code = h.weather_code[i];
                const infoH = getMeteoInfo(code);
                const temp = Math.round(h.temperature_2m[i]) + "°";
                const precipVal = h.precipitation[i] || 0;
                const windVal = Math.round(h.wind_speed_10m[i] || 0);
                const pioggia = precipVal > 0 ? "💧 " + precipVal + "mm" : "";
                const vento = windVal + " km/h";

                let stileCard = "";
                if (precipVal > 0 || codiciPioggia.includes(code)) {{
                    stileCard = "background:#fee2e2; border-color:#fca5a5;";
                }} else if ([0, 1, 2, 3].includes(code) && windVal < 28) {{
                    stileCard = "background:#dcfce7; border-color:#86efac;";
                }}

                cardsHtml += `
                <div class="hour-card" style="${{stileCard}}">
                    <div class="hour-time">${{giorno}}</div>
                    <div class="hour-icon">${{infoH.icon}}</div>
                    <div class="hour-temp">${{temp}}</div>
                    <div class="hour-rain">${{pioggia}}</div>
                    <div class="hour-wind">💨 ${{vento}}</div>
                </div>`;
            }}
            document.getElementById("fascia-oraria").innerHTML = cardsHtml;
        }})
        .catch(() => {{
            document.getElementById("ora-live").textContent = "dato live non raggiungibile";
        }});
</script>
</body>
</html>
"""

  with open(loc["file_html"], "w", encoding="utf-8") as f:
    f.write(html_content)
  print(f"Pagina {loc['file_html']} ({loc['nome']}) aggiornata con successo!")


for loc in LOCALITA:
  genera_pagina(loc)
  time.sleep(2)
