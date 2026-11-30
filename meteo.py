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
        details.accordion summary .acc-hint {{ font-size: 0.7
