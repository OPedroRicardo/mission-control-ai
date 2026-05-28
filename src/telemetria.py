"""
AgroSat — Pipeline de coleta e simulação de dados
==================================================
Camada 1: Telemetria do satélite  (simulação paramétrica)
Camada 2: NDVI / dado espectral   (API Sentinel Hub / fallback sintético)
Camada 3: Negócio / Agro          (APIs abertas INMET + CONAB + sintético)

Saída: agrosat_dados.csv  +  agrosat_dados.json
"""

import json
import math
import random
import time
import warnings
from datetime import datetime, timezone, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from src.ui import show_data_banner, show_pipeline_step, show_success, show_info, show_task, show_summary

warnings.filterwarnings("ignore")

SEED = 42
N_ORBITS      = 14          # ~1 dia de operação (CBERS-4A: ~14 órbitas/dia)
SAMPLES_ORBIT = 90          # pontos por órbita (a cada ~1 min em passagem útil)
OUTPUT_DIR    = Path("./data")

# Área de interesse: Mato Grosso (principal estado sojicultor do Brasil)
ROI = {
    "lat_center": -12.5,
    "lon_center": -55.5,
    "name": "Mato Grosso — Soja",
}

# Culturas para simular fenologia
CULTURAS = ["soja", "milho_2a", "algodao", "pastagem_degradada"]

class Telemetria:
    def __init__(self):
        random.seed(SEED)
        np.random.seed(SEED)
        show_data_banner()

    def simular_telemetria(self, n_orbits: int = N_ORBITS, samples: int = SAMPLES_ORBIT) -> pd.DataFrame:
        """
        Simula telemetria de satélite multiespectral em LEO (~620 km, similar CBERS-4A).

        Parâmetros modelados com física simplificada:
        - Temperatura payload: ciclo eclipse/sol + aquecimento sensor
        - NDVI health: degradação gradual do sensor com eventos de anomalia
        - Armazenamento: acúmulo de dados + downlink periódico
        - Janela downlink: passagem sobre estações (Cuiabá, Cachoeira Paulista)
        - Atitude (roll, pitch, yaw): controle ADCS com ruído de gimbal
        """
        show_pipeline_step("[1/3]", "Gerando telemetria do satélite...")

        PERIOD_MIN = 97.4          # período orbital CBERS-4A em minutos
        ECLIPSE_FRAC = 0.35        # ~35% em eclipse por órbita
        T_SPACE = -20.0            # temperatura em eclipse (°C)
        T_SUN   = 45.0             # temperatura em sol pleno (°C)
        T_OP    = 28.0             # temperatura operacional nominal (°C)
        MEM_MAX_GB = 128.0         # capacidade de armazenamento (GB)
        DOWNLINK_RATE_GBMIN = 3.2  # taxa de downlink (GB/min)
        SENSOR_RATE_GBMIN = 0.8    # taxa de geração de dados por órbita útil

        # Estações de downlink (janelas a cada ~N órbitas)
        DOWNLINK_ORBITS = [2, 5, 9, 13]

        records = []
        t0 = datetime(2025, 7, 1, 8, 0, 0, tzinfo=timezone.utc)
        mem_gb = 24.0              # memória inicial
        sensor_degradation = 0.0   # acumula ao longo da missão

        for orbit in range(n_orbits):
            is_downlink_pass = orbit in DOWNLINK_ORBITS

            for s in range(samples):
                # Fase orbital (0 = perigeu, pi = eclipse center)
                phase = (s / samples) * 2 * math.pi
                in_eclipse = math.sin(phase) < -0.6

                # Timestamp
                t = t0 + timedelta(
                    minutes=orbit * PERIOD_MIN + s * (PERIOD_MIN / samples)
                )

                # Temperatura do payload óptico
                t_base = T_SPACE if in_eclipse else T_SUN
                # Aquecimento resistivo mantém ~T_OP
                t_payload = T_OP + (t_base - T_OP) * 0.15 + np.random.normal(0, 0.8)
                # Evento térmico raro
                if random.random() < 0.002:
                    t_payload += random.uniform(3, 8)

                # Saúde do sensor NDVI (0–100, degradação gradual + noise)
                sensor_degradation += 0.0001
                anomaly = 1.0 if random.random() < 0.005 else 0.0
                ndvi_sensor_health = max(
                    60.0,
                    100.0 - sensor_degradation * 100 - anomaly * 12 + np.random.normal(0, 0.3)
                )

                # Armazenamento
                if in_eclipse:
                    mem_gb += 0.0  # sensor desligado em eclipse
                else:
                    mem_gb = min(MEM_MAX_GB, mem_gb + SENSOR_RATE_GBMIN * (PERIOD_MIN / samples))

                if is_downlink_pass and s == int(samples * 0.6):
                    downlink_gb = mem_gb * 0.85
                    mem_gb -= downlink_gb
                else:
                    downlink_gb = 0.0

                mem_pct = (mem_gb / MEM_MAX_GB) * 100

                # Downlink ativo?
                downlink_active = is_downlink_pass and abs(s - int(samples * 0.6)) < 8
                downlink_rate = DOWNLINK_RATE_GBMIN if downlink_active else 0.0
                snr_db = np.random.normal(28.5, 1.2) if downlink_active else 0.0

                # Atitude (ADCS — controle ativo com ruído de roda de reação)
                roll  = np.random.normal(0, 0.05) + 0.01 * math.sin(phase * 3)
                pitch = np.random.normal(0, 0.04) + 0.008 * math.cos(phase * 2)
                yaw   = np.random.normal(0, 0.06)
                atitude_ok = abs(roll) < 0.3 and abs(pitch) < 0.3

                # Tensão dos painéis solares
                v_panel = 28.4 + (0 if in_eclipse else 2.1 * abs(math.sin(phase))) + np.random.normal(0, 0.05)

                records.append({
                    "timestamp_utc":        t.isoformat(),
                    "orbit_num":            orbit + 1,
                    "phase_rad":            round(phase, 4),
                    "in_eclipse":           in_eclipse,
                    "temp_payload_c":       round(t_payload, 2),
                    "ndvi_sensor_health_pct": round(ndvi_sensor_health, 2),
                    "mem_used_gb":          round(mem_gb, 2),
                    "mem_capacity_gb":      MEM_MAX_GB,
                    "mem_used_pct":         round(mem_pct, 1),
                    "downlink_active":      downlink_active,
                    "downlink_rate_gbmin":  round(downlink_rate, 2),
                    "downlink_snr_db":      round(snr_db, 2),
                    "downlink_gb_dumped":   round(downlink_gb, 2),
                    "roll_deg":             round(math.degrees(roll), 4),
                    "pitch_deg":            round(math.degrees(pitch), 4),
                    "yaw_deg":              round(math.degrees(yaw), 4),
                    "atitude_ok":           atitude_ok,
                    "solar_panel_v":        round(v_panel, 3),
                })

        df = pd.DataFrame(records)
        show_success(f"{len(df)} registros de telemetria gerados ({n_orbits} órbitas)")
        return df

    def coletar_ndvi_sentinel(self, lat: float, lon: float, dias: int = 30) -> pd.DataFrame | None:
        """
        Tenta coletar NDVI real via API pública do Copernicus DataSpace (sem autenticação).
        Retorna None se indisponível (ativa fallback sintético).
        """
        show_pipeline_step("[2/3]", "Tentando coletar NDVI real (Copernicus DataSpace)...")
        try:
            # Busca catálogo de imagens Sentinel-2 L2A
            bbox = f"{lon-0.5},{lat-0.5},{lon+0.5},{lat+0.5}"
            end_date = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            start_date = (datetime.now(timezone.utc) - timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%SZ")

            url = (
                "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
                f"?$filter=Collection/Name eq 'SENTINEL-2' and "
                f"OData.CSC.Intersects(area=geography'SRID=4326;POINT({lon} {lat})') and "
                f"ContentDate/Start gt {start_date} and ContentDate/Start lt {end_date} and "
                f"Attributes/OData.CSC.DoubleAttribute/any(att:att/Name eq 'cloudCover' and att/OData.CSC.DoubleAttribute/Value lt 20)"
                "&$orderby=ContentDate/Start desc&$top=5&$select=Name,ContentDate,Footprint"
            )
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                items = data.get("value", [])
                if items:
                    show_success(f"{len(items)} imagens Sentinel-2 encontradas (catálogo)")
                    show_info("Download requer autenticação — usando série temporal sintética calibrada")
                    return None
                else:
                    show_info("Sem imagens recentes com < 20% nuvens — usando sintético")
                    return None
        except Exception as e:
            show_info(f"API indisponível ({e}) — usando sintético")
            return None

    def simular_ndvi_fenologico(self, n_dias: int = 180, culturas: list = CULTURAS) -> pd.DataFrame:
        """
        Simula séries temporais NDVI com curva fenológica realista por cultura.

        Modelo: curva duplo-logística (Elmore et al.) + ruído atmosférico + anomalias.
        Janela temporal: safra 2024/25 (plantio out, colheita mar/abr).
        """
        show_task("Gerando séries NDVI fenológicas...")

        # Parâmetros fenológicos por cultura (DOY relativo ao plantio)
        FENOLOGIA = {
            "soja": {
                "plantio_dia": 0, "emergencia": 10, "ndvi_max": 0.88,
                "pico_dia": 75, "colheita_dia": 130, "ndvi_solo": 0.18,
                "cor": "#2E7D32"
            },
            "milho_2a": {
                "plantio_dia": 45, "emergencia": 55, "ndvi_max": 0.82,
                "pico_dia": 110, "colheita_dia": 160, "ndvi_solo": 0.15,
                "cor": "#F9A825"
            },
            "algodao": {
                "plantio_dia": 20, "emergencia": 35, "ndvi_max": 0.75,
                "pico_dia": 95, "colheita_dia": 170, "ndvi_solo": 0.16,
                "cor": "#FFFFFF"
            },
            "pastagem_degradada": {
                "plantio_dia": 0, "emergencia": 0, "ndvi_max": 0.45,
                "pico_dia": 60, "colheita_dia": 180, "ndvi_solo": 0.22,
                "cor": "#8D6E63"
            },
        }

        datas = [datetime(2024, 10, 1) + timedelta(days=i) for i in range(n_dias)]
        records = []

        for i, data in enumerate(datas):
            row = {"data": data.strftime("%Y-%m-%d"), "doy_cultura": i}

            # Cobertura de nuvens (maior no verão brasileiro — dez/jan)
            mes = data.month
            cloud_base = 0.4 if mes in [12, 1, 2] else 0.15
            cloud_pct = max(0, min(100, np.random.beta(2, 5) * 100 * (1 + cloud_base)))
            row["cloud_cover_pct"] = round(cloud_pct, 1)
            row["pixel_valido"] = cloud_pct < 20

            for cultura, p in FENOLOGIA.items():
                if cultura not in culturas:
                    continue

                # Curva fenológica duplo-logística simplificada
                t = i
                t_plant = p["plantio_dia"]
                t_peak  = p["pico_dia"]
                t_harv  = p["colheita_dia"]
                ndvi_max = p["ndvi_max"]
                ndvi_min = p["ndvi_solo"]

                if t < t_plant:
                    ndvi = ndvi_min
                elif t <= t_peak:
                    # Crescimento sigmoide
                    k = 0.08
                    ndvi = ndvi_min + (ndvi_max - ndvi_min) / (1 + math.exp(-k * (t - (t_plant + t_peak) / 2)))
                elif t <= t_harv:
                    # Senescência
                    k = 0.06
                    ndvi = ndvi_min + (ndvi_max - ndvi_min) / (1 + math.exp(k * (t - t_peak * 1.1)))
                else:
                    ndvi = ndvi_min

                # Ruído atmosférico e variação espacial
                ndvi += np.random.normal(0, 0.015)
                # Evento de estresse hídrico (~30 dias depois do pico)
                if abs(t - (t_peak + 25)) < 5 and random.random() < 0.4:
                    ndvi -= random.uniform(0.05, 0.12)

                ndvi = max(ndvi_min - 0.02, min(0.95, ndvi))

                row[f"ndvi_{cultura}"] = round(ndvi, 4)

                # Bandas espectrais sintéticas (relação NDVI = (NIR-R)/(NIR+R))
                r_red = random.uniform(0.04, 0.12)
                r_nir = r_red * (1 + ndvi) / (1 - ndvi) if ndvi < 0.99 else 0.9
                row[f"red_{cultura}"]  = round(r_red, 4)
                row[f"nir_{cultura}"]  = round(r_nir, 4)
                row[f"evi_{cultura}"]  = round(2.5 * (r_nir - r_red) / (r_nir + 6 * r_red - 7.5 * 0.025 + 1), 4)

            records.append(row)

        df = pd.DataFrame(records)
        show_success(f"{len(df)} datas × {len(culturas)} culturas geradas")
        return df

    def coletar_clima_inmet(self, lat: float, lon: float, dias: int = 180) -> pd.DataFrame | None:
        """
        Coleta dados climáticos da API aberta do INMET (estação automática mais próxima).
        Fallback para sintético se API indisponível.
        """
        show_pipeline_step("[3/3]", "Tentando coletar dados climáticos (INMET API)...")
        try:
            # Busca estações automáticas próximas ao ROI
            url_stations = "https://apitempo.inmet.gov.br/estacoes/T"
            resp = requests.get(url_stations, timeout=10)
            if resp.status_code != 200:
                raise ConnectionError(f"Status {resp.status_code}")

            stations = resp.json()
            # Filtra estações no MT com dados recentes
            mt_stations = [
                s for s in stations
                if s.get("SG_ESTADO") == "MT" and s.get("CD_SITUACAO") == "Operante"
            ]

            if not mt_stations:
                raise ValueError("Nenhuma estação operante em MT")

            # Estação mais próxima ao centro do ROI
            def dist(s):
                try:
                    return abs(float(s["VL_LATITUDE"]) - lat) + abs(float(s["VL_LONGITUDE"]) - lon)
                except:
                    return 999

            estacao = min(mt_stations, key=dist)
            cd = estacao["CD_ESTACAO"]
            show_success(f"Estação INMET: {estacao.get('DC_NOME','?')} ({cd})")

            # Coleta dados horários do último mês (API pública)
            hoje = datetime.now()
            inicio = (hoje - timedelta(days=30)).strftime("%Y-%m-%d")
            fim = hoje.strftime("%Y-%m-%d")
            url_data = f"https://apitempo.inmet.gov.br/estacao/{inicio}/{fim}/{cd}"
            resp2 = requests.get(url_data, timeout=15)
            if resp2.status_code != 200:
                raise ConnectionError(f"Dados: status {resp2.status_code}")

            raw = resp2.json()
            if not raw:
                raise ValueError("Resposta vazia")

            rows = []
            for item in raw:
                try:
                    rows.append({
                        "data":          item.get("DT_MEDICAO", ""),
                        "hora_utc":      item.get("HR_MEDICAO", ""),
                        "temp_ar_c":     float(item["TEM_INS"]) if item.get("TEM_INS") else None,
                        "precip_mm":     float(item["CHUVA"])   if item.get("CHUVA")   else 0.0,
                        "umid_rel_pct":  float(item["UMD_INS"]) if item.get("UMD_INS") else None,
                        "vento_ms":      float(item["VEN_VEL"]) if item.get("VEN_VEL") else None,
                        "rad_global_wm2": float(item["RAD_GLO"]) if item.get("RAD_GLO") else None,
                        "fonte":         "INMET_real",
                    })
                except (KeyError, TypeError, ValueError):
                    continue

            if rows:
                df = pd.DataFrame(rows).dropna(subset=["temp_ar_c"])
                show_success(f"{len(df)} registros reais do INMET coletados")
                return df
            else:
                raise ValueError("Nenhum registro válido")

        except Exception as e:
            show_info(f"INMET indisponível ({e}) — usando sintético")
            return None

    def simular_clima_agro(self, n_dias: int = 180) -> pd.DataFrame:
        """
        Simula dados climáticos e agronômicos para MT (Mato Grosso).
        Inclui: temperatura, precipitação, ET₀ (Hargreaves), necessidade hídrica,
        decisão de irrigação e eventos de seguro por índice.
        """
        show_task("Gerando dados climáticos e agronômicos sintéticos...")

        records = []
        t0 = datetime(2024, 10, 1)
        precip_acum = 0.0

        for i in range(n_dias):
            data = t0 + timedelta(days=i)
            mes = data.month
            doy = data.timetuple().tm_yday

            # Temperatura (ciclo sazonal + ruído)
            t_max = 32 + 4 * math.sin((doy - 15) / 365 * 2 * math.pi) + np.random.normal(0, 1.5)
            t_min = 20 + 3 * math.sin((doy - 15) / 365 * 2 * math.pi) + np.random.normal(0, 1.2)
            t_med = (t_max + t_min) / 2

            # Precipitação (bimodal: chuvosa out-mar, seca abr-set)
            precip_mean = 8.5 if mes in [10, 11, 12, 1, 2, 3] else 0.8
            precip = max(0, np.random.exponential(precip_mean) if random.random() < 0.35 else 0)
            precip_acum = precip_acum * 0.95 + precip  # memória de curto prazo

            # Radiação solar (MJ/m²/dia) — maior no verão
            rad = max(12, 22 + 3 * math.sin((doy - 172) / 365 * 2 * math.pi) + np.random.normal(0, 1.5))

            # ET₀ Hargreaves simplificado (mm/dia)
            et0 = 0.0023 * (t_med + 17.8) * (t_max - t_min) ** 0.5 * rad * 0.408
            et0 = max(2, round(et0 + np.random.normal(0, 0.3), 2))

            # Déficit hídrico da soja (Kc × ET₀ - precip)
            kc_soja = 1.15 if 60 <= i <= 100 else (0.5 if i < 15 or i > 120 else 0.85)
            etc_soja = kc_soja * et0
            deficit_hidrico = max(0, etc_soja - precip)

            # Decisão de irrigação (pivô central)
            # Irriga se déficit > 4 mm/dia E não choveu há 3+ dias
            irriga = deficit_hidrico > 4.0 and precip_acum < 5.0
            lam_irrig = round(deficit_hidrico * 1.1, 2) if irriga else 0.0

            # Índice de estresse hídrico para seguro
            estresse = min(1.0, deficit_hidrico / 8.0)

            # Gatilho de sinistro (seguro por índice NDVI — patamar de estresse acumulado)
            sinistro_potencial = estresse > 0.7 and mes in [1, 2, 3]  # florescimento crítico

            records.append({
                "data":                  data.strftime("%Y-%m-%d"),
                "doy":                   doy,
                "temp_max_c":            round(t_max, 1),
                "temp_min_c":            round(t_min, 1),
                "temp_med_c":            round(t_med, 1),
                "precip_mm":             round(precip, 2),
                "precip_acum7d_mm":      round(precip_acum, 2),
                "rad_mj_m2":             round(rad, 2),
                "et0_mm":                round(et0, 2),
                "etc_soja_mm":           round(etc_soja, 2),
                "deficit_hidrico_mm":    round(deficit_hidrico, 2),
                "irriga_pivo":           irriga,
                "lam_irrigacao_mm":      lam_irrig,
                "estresse_hidrico_idx":  round(estresse, 3),
                "sinistro_potencial":    sinistro_potencial,
                "fonte":                 "sintetico_MT",
            })

        df = pd.DataFrame(records)
        show_success(f"{len(df)} dias de dados agronômicos gerados")
        return df

    def exportar(self, df_telemetria, df_ndvi, df_agro, output_dir: Path = OUTPUT_DIR):
        show_pipeline_step("[→]", "Exportando dados...")

        # CSV individuais por camada
        out_tel  = output_dir /  "agrosat_telemetria.csv"
        out_ndvi = output_dir / "agrosat_ndvi.csv"
        out_agro = output_dir / "agrosat_agro.csv"

        df_telemetria.to_csv(out_tel,  index=False)
        df_ndvi.to_csv(out_ndvi,       index=False)
        df_agro.to_csv(out_agro,       index=False)

        # JSON consolidado com metadados
        meta = {
            "projeto": "AgroSat — Sensoriamento Agrícola",
            "gerado_em": datetime.now(timezone.utc).isoformat(),
            "roi": ROI,
            "camadas": {
                "telemetria": {
                    "descricao": "Telemetria simulada do satélite (CBERS-4A like)",
                    "registros": len(df_telemetria),
                    "campos_chave": [
                        "temp_payload_c", "ndvi_sensor_health_pct",
                        "mem_used_pct", "downlink_active", "atitude_ok"
                    ],
                    "arquivo": str(out_tel.name),
                },
                "ndvi": {
                    "descricao": "Séries NDVI fenológicas por cultura (Mato Grosso)",
                    "registros": len(df_ndvi),
                    "culturas": CULTURAS,
                    "arquivo": str(out_ndvi.name),
                },
                "agro": {
                    "descricao": "Dados climáticos e decisão irrigação/seguro",
                    "registros": len(df_agro),
                    "campos_chave": [
                        "et0_mm", "deficit_hidrico_mm",
                        "irriga_pivo", "estresse_hidrico_idx", "sinistro_potencial"
                    ],
                    "arquivo": str(out_agro.name),
                },
            },
            "personas": {
                "engenheiro_ops": "Monitora telemetria: temp_payload, ndvi_sensor_health, mem_used_pct, atitude_ok",
                "produtor_rural":  "Consome NDVI por talhão: ndvi_soja, irriga_pivo, lam_irrigacao_mm",
                "analista_seguro": "Usa estresse_hidrico_idx + sinistro_potencial + ndvi no florescimento",
            },
            "preview": {
                "telemetria": df_telemetria.head(3).to_dict(orient="records"),
                "ndvi":       df_ndvi.head(3).to_dict(orient="records"),
                "agro":       df_agro.head(3).to_dict(orient="records"),
            }
        }

        out_json_path = output_dir / "agrosat_dados.json"
        with open(out_json_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2, default=str)

        return out_tel, out_ndvi, out_agro, out_json_path, meta

    def coletar(self):
        t_start = time.time()

        # Camada 1
        df_tel = self.simular_telemetria()

        # Camada 2
        self.coletar_ndvi_sentinel(ROI["lat_center"], ROI["lon_center"])
        df_ndvi = self.simular_ndvi_fenologico()

        # Camada 3
        df_agro_real = self.coletar_clima_inmet(ROI["lat_center"], ROI["lon_center"])
        df_agro = df_agro_real if df_agro_real is not None else self.simular_clima_agro()

        # Exporta
        out_tel, out_ndvi, out_agro, out_json_path, data = self.exportar(df_tel, df_ndvi, df_agro)

        elapsed = time.time() - t_start
        show_summary(elapsed, {
            "agrosat_telemetria.csv": len(df_tel),
            "agrosat_ndvi.csv":       len(df_ndvi),
            "agrosat_agro.csv":       len(df_agro),
            "agrosat_dados.json":     "metadados + preview",
        })

        return data