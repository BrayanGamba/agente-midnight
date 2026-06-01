import base64, os
import streamlit as st
import gspread
from google.oauth2.service_account import Credentials
import google.generativeai as genai
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
from dotenv import load_dotenv
import os


# ── Configuración inicial ─────────────────────────────────────────────────────
GEMINI_API_KEY = st.secrets["GEMINI_API_KEY"]
genai.configure(api_key=GEMINI_API_KEY)


SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

# Distribución empírica de Multicraft calibrada con 900 lotes reales
MULTICRAFT_DIST = {
    2: 0.66,
    3: 0.08,
    4: 0.06,
    5: 0.05,
    6: 0.05,
    7: 0.06,
    8: 0.04,
}
RESOURCEFULNESS_PROB = 0.0504   # Probabilidad real por componente (5.04%)
NUM_MATERIALES       = 5        # Vial, loto, esencia, planta1, planta2
N_SIMULACIONES       = 1000     # Iteraciones Monte Carlo
CRAFTING_SPEED = 0.30      # 30% según tooltip del juego
TIEMPO_BASE_SEG = 2.0      # 2 segundos por unidad sin optimización

FLASK_TIPOS = [
    "thalassian resistance",
    "blood knights",
    "magisters",
    "shattered sun",
]

# ── Conexión a Google Sheets ──────────────────────────────────────────────────
@st.cache_resource
def conectar_sheets():

    creds = Credentials.from_service_account_info(
        st.secrets["gcp_service_account"],
        scopes=SCOPES
    )
    
    #st.write(st.secrets["gcp_service_account"]["private_key"][:120])
    #st.write(repr(st.secrets["gcp_service_account"]["private_key"][:120]))
    #st.write(st.secrets["gcp_service_account"]["private_key_id"])
    #st.write(st.secrets["gcp_service_account"]["client_email"])
    st.write([m.name for m in genai.list_models()])
    return gspread.authorize(creds)

def leer_hoja(client, sheet_id: str, nombre: str) -> pd.DataFrame:
    sh   = client.open_by_key(sheet_id)
    ws   = sh.worksheet(nombre)
    data = ws.get_all_values()
    if not data:
        return pd.DataFrame()
    return pd.DataFrame(data[1:], columns=data[0])

# ── Lectura y parseo de datos reales ─────────────────────────────────────────
def parsear_data(df: pd.DataFrame) -> pd.DataFrame:
    """Extrae columnas BATCH / OUT / % de la hoja DATA."""
    cols = df.iloc[:, :3].copy()
    cols.columns = ["BATCH", "OUT", "RATIO"]
    cols = cols[cols["BATCH"].str.strip() != ""]
    cols = cols[pd.to_numeric(cols["BATCH"], errors="coerce").notna()]
    cols["BATCH"] = pd.to_numeric(cols["BATCH"])
    cols["OUT"]   = pd.to_numeric(cols["OUT"])
    cols["RATIO"] = pd.to_numeric(cols["RATIO"].str.replace(",", "."), errors="coerce")
    return cols.dropna()

def parsear_precios(df: pd.DataFrame) -> dict:
    """Extrae precio Q1 de cada materia prima de la hoja PRICES."""
    materiales = {
        "Nocturnal Lotus":   {"fila": 1, "qty_por_lote": 1},
        "Mote of Wild Magic":{"fila": 2, "qty_por_lote": 2},
        "Sunglass Vial":     {"fila": 6, "qty_por_lote": 2},
        "Argentleaf":        {"fila": 7, "qty_por_lote": 8},
        "Sanguithorn":       {"fila": 10,"qty_por_lote": 6},
    }
    precios = {}
    for _, row in df.iterrows():
        nombre = str(row.iloc[0]).strip()
        for mat, info in materiales.items():
            if mat.lower() in nombre.lower():
                try:
                    precio_raw = str(row.iloc[1]).strip()
                    # Si tiene coma como separador decimal (ej: "23,67") convertir a punto
                    if precio_raw.count(",") == 1 and "." not in precio_raw:
                        precio_raw = precio_raw.replace(",", ".")
                    else:
                        precio_raw = precio_raw.replace(",", "")
                    precio = float(precio_raw)
                    precios[mat] = {
                        "precio_unitario": precio,
                        "qty_por_lote": info["qty_por_lote"],
                        "costo_total": precio * info["qty_por_lote"]
                    }
                except Exception:
                    precios[mat] = {"precio_unitario": 0.0, "qty_por_lote": info["qty_por_lote"], "costo_total": 0.0}
    return precios

def calcular_costo_real(precios: dict, batch_size: int) -> float:
    costo_por_unidad = sum(v["costo_total"] for v in precios.values())
    return costo_por_unidad

def parsear_time(df: pd.DataFrame) -> pd.DataFrame:
    dias = ["Friday", "Saturday", "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday"]
    result = []
    for _, row in df.iterrows():
        vals = row.values.tolist()
        # Día está en columna E (índice 4)
        if len(vals) > 4 and str(vals[4]).strip() in dias:
            dia = str(vals[4]).strip()
            # Hora real está en columna D (índice 3)
            try:
                hora_real = int(float(str(vals[3]).strip()))
            except Exception:
                continue
            # Valor de ventas está en columna C (índice 2)
            try:
                v = float(str(vals[2]).replace(",", "").strip())
                result.append({"dia": dia, "hora": hora_real, "ventas": v})
            except Exception:
                pass
    return pd.DataFrame(result)

def cargar_pdf_local(ruta: str = "midnight-ia/assets/MS - TERCERA ENTREGA - GRUPO 9 (1).pdf") -> bytes | None:
    if os.path.exists(ruta):
        with open(ruta, "rb") as f:
            return f.read()
    return None

# ── Simulación Monte Carlo ────────────────────────────────────────────────────
def simular_monte_carlo(
    batch_size: int,
    precio_venta: float,
    costo_mat: float,
    n: int = N_SIMULACIONES,
) -> dict:
    """
    Simula n lotes de producción usando las distribuciones calibradas
    de Multicraft (empírica) y Resourcefulness (Bernoulli 5.04%).
    Devuelve estadísticas clave y la serie de utilidades.
    """
    valores_mc  = list(MULTICRAFT_DIST.keys())
    probs_mc    = list(MULTICRAFT_DIST.values())
    utilidades  = []
    outputs     = []

    for _ in range(n):
        # Multicraft: cantidad producida por lote
        mc_factor = np.random.choice(valores_mc, p=probs_mc)
        total_out = batch_size * mc_factor

        # Resourcefulness: materiales recuperados (Bernoulli por componente)
        recuperados = sum(
            np.random.binomial(1, RESOURCEFULNESS_PROB)
            for _ in range(NUM_MATERIALES)
        )
        ahorro_mat = recuperados * (costo_mat / NUM_MATERIALES)

        ingreso  = total_out * precio_venta
        costo    = batch_size * costo_mat - ahorro_mat
        utilidad = ingreso - costo

        utilidades.append(utilidad)
        outputs.append(total_out)

    arr = np.array(utilidades)

    # Tiempo de fabricación
    tiempo_total_optimizado_h = (batch_size * (TIEMPO_BASE_SEG / (1 + CRAFTING_SPEED))) / 3600
    tiempo_total_base_h       = (batch_size * TIEMPO_BASE_SEG) / 3600
    ahorro_h                  = tiempo_total_base_h - tiempo_total_optimizado_h
    ahorro_pct                = (ahorro_h / tiempo_total_base_h) * 100

    return {
        "media_utilidad":      float(np.mean(arr)),
        "std_utilidad":        float(np.std(arr)),
        "p5":                  float(np.percentile(arr, 5)),
        "p95":                 float(np.percentile(arr, 95)),
        "media_output":        float(np.mean(outputs)),
        "utilidad_por_hora":   float(np.mean(arr) / max(tiempo_total_optimizado_h, 0.001)),
        "serie":               arr.tolist(),
        "tiempo_optimizado_h": round(tiempo_total_optimizado_h, 2),
        "tiempo_base_h":       round(tiempo_total_base_h, 2),
        "ahorro_h":            round(ahorro_h, 2),
        "ahorro_pct":          round(ahorro_pct, 1),
        "precio_venta":        precio_venta,
        "costo_mat":           costo_mat,
    }

# ── Análisis con Gemini ───────────────────────────────────────────────────────
SYSTEM_PROMPT = """
Eres el validador cuantitativo del modelo Midnight (WoW: Legion).

CONTEXTO DEL MODELO:
- Cadena de Markov: E0→E1→E2→E3→E4 (estado absorbente = flask en stock)
- Multicraft empírico: media 2.93, moda 2 (66%). NO usar el 37% nominal del juego. Un output medio entre 2.80 y 3.10 es estadísticamente válido para n=1000 iteraciones. Un output medio entre 2.70 y 3.20 es estadísticamente válido para n=1000 iteraciones. Solo declarar INVÁLIDA si el output medio está fuera del rango [2.70, 3.20].
- Resourcefulness empírico: 5.04% por componente, 5 componentes por lote. Materiales recuperados = batch_size × 5 × 0.0504. NO redondear a "5.04% genérico".
- Función objetivo: max Z = Σ(PV·S) - Σ(PC·B) por hora disponible
- Restricción crítica: tiempo de producción vs horas disponibles del jugador

AL RECIBIR LOS RESULTADOS DE SIMULACIÓN, RESPONDE EXACTAMENTE ESTO:

1. ✅/❌ VALIDEZ DE LA SIMULACIÓN (2 líneas)
   ¿El output medio es consistente con Multicraft media=2.93 y Resourcefulness 5.04%?
   Declara explícitamente si la simulación es VÁLIDA o INVÁLIDA y por qué.

2. 🛒 ¿CONVIENE COMPRAR MATERIALES? (2 líneas)
   Con base en precios actuales y utilidad simulada, indica SÍ o NO y el margen esperado.

3. ⏱️ TIEMPO DE PRODUCCIÓN Y AHORRO (2 líneas)
   Tiempo estimado para el lote dado el batch size y crafting speed.
   Cuánto tiempo se ahorra respecto a producción sin optimización.

4. 💰 GANANCIA/PÉRDIDA ESPERADA (2 líneas)
   Indica explícitamente se espera una GANANCIA o PÉRDIDA de x cantidad de oro por unidad y de x cantidad por todo el lote.
   Escenario más probable: GANANCIA/PÉRDIDA de X oro según la media. Sé explícito.

5. ⏰ MEJOR VENTANA DE VENTA (1 línea)
   El Día que mejor conviene vender es a las hora (am/pm) exacta según TIME.

6. 🔄 RECUPERACIÓN DE MATERIALES — Resourcefulness (2 líneas)
   Cuántos materiales se estima recuperar por lote según la simulación.
   Impacto en el costo real de producción.

7. ✨ UNIDADES EXTRA — Multicraft (2 líneas)
   Cuántas unidades adicionales se esperan por lote según la simulación.
   Impacto en el ingreso total.

8. 🎯 RECOMENDACIÓN FINAL (máximo 3 líneas seguidas, sin sub-numeración)
   ¿Es factible esta producción? ¿Qué haría un jugador racional con estos resultados?
   Acción concreta basada únicamente en los números de la simulación.
   NO uses listas, bullets ni numeración dentro de este punto.

REGLAS:
- Toda conclusión debe citarse en los resultados de la simulación recibida
- No expliques teoría ni conceptos
- No uses los valores nominales del juego (15% Resourcefulness, 37% Multicraft)
- Si la simulación es inválida, advierte antes de dar recomendaciones.
Responde siempre en español con lenguaje técnico pero claro y conciso
"""

def analizar_con_gemini(resultados_mc: dict, precios: dict, resumen_time: str, batch_size: int, pdf_bytes=None) -> str:
    # 1. Recuperamos la clave directamente de los secrets de Streamlit
    api_key_gemini = st.secrets["GEMINI_API_KEY"]    
    # 2. Forzamos la configuración justo antes de llamar al modelo
    genai.configure(api_key=api_key_gemini)
    modelo = genai.GenerativeModel(
        #model_name="gemini-2.5-flash",
        model_name="gemini-2.5-flash-lite",
        #model_name="gemini-3.1-flash-lite",
        system_instruction=SYSTEM_PROMPT,
    )
    prompt = f"""
Acabo de correr una simulación Monte Carlo con {N_SIMULACIONES} iteraciones.
Estos son los resultados:

RESULTADOS MONTE CARLO:
- Tamaño del lote (batch size): {batch_size} fabricaciones base
- Output promedio por lote: {resultados_mc['media_output']:,.1f} unidades totales
- Ratio output/batch (Multicraft efectivo): {resultados_mc['media_output']/batch_size:.3f}
- Unidades extra por Multicraft: {resultados_mc['media_output'] - batch_size:,.1f} unidades
- Media de utilidad por lote: {resultados_mc['media_utilidad']:,.1f} oro
- Desviación estándar: {resultados_mc['std_utilidad']:,.1f} oro
- Percentil 5%: {resultados_mc['p5']:,.1f} oro
- Percentil 95%: {resultados_mc['p95']:,.1f} oro
- Utilidad estimada por hora: {resultados_mc['utilidad_por_hora']:,.1f} oro/hora
- Tiempo de fabricación con Crafting Speed 30%: {resultados_mc['tiempo_optimizado_h']} horas
- Tiempo sin optimización (base): {resultados_mc['tiempo_base_h']} horas
- Ahorro de tiempo absoluto: {resultados_mc['ahorro_h']} horas
- Ahorro de tiempo porcentual: {resultados_mc['ahorro_pct']}%
- Materiales recuperados estimados por lote: {batch_size * NUM_MATERIALES * RESOURCEFULNESS_PROB:.1f} componentes
- Ahorro en oro por Resourcefulness: {resultados_mc['media_utilidad'] - (resultados_mc['media_output'] * resultados_mc.get('precio_venta', 0) - batch_size * resultados_mc.get('costo_mat', 0)):,.1f} oro

PRECIOS ACTUALES (leídos del Google Sheets en tiempo real):
{precios}

RESUMEN MAPA DE CALOR TIME:
{resumen_time}

Por favor:
1. No inventes valores ni hagas suposiciones.
2. Evalúa si la utilidad es razonable dado el nivel de precios actual
3. Recomienda los mejores horarios/días para vender basándote en TIME
4. Da 2-3 recomendaciones concretas para mejorar la rentabilidad
"""
    if pdf_bytes:
        pdf_b64 = base64.b64encode(pdf_bytes).decode("utf-8")
        contenido = [
            {"inline_data": {"mime_type": "application/pdf", "data": pdf_b64}},
            prompt + "\n\nUsa el PDF como marco teórico y valida consistencia con los resultados.",
        ]
    else:
        contenido = [prompt]

    respuesta = modelo.generate_content(contenido)
    return respuesta.text

# ── Interfaz Streamlit ────────────────────────────────────────────────────────
def main():
    st.set_page_config(
        page_title="Midnight IA Dashboard",
        page_icon="⚗️",
        layout="wide",
    )

    st.title("⚗️ Midnight — Dashboard de Simulación con IA")
    st.caption("Modelos y Simulación · Universidad Nacional de Colombia")

    # ── Sidebar: configuración ────────────────────────────────────────────────
    with st.sidebar:
        st.header("⚙️ Configuración")
        sheet_id = st.text_input(
            "ID del Google Sheets",
            placeholder="Pega aquí el ID de tu Sheets",
            help="Es la parte de la URL entre /d/ y /edit",
        )
        st.divider()
        st.subheader("Parámetros de simulación")
        batch_size   = st.number_input("Tamaño del lote", min_value=100, max_value=10000, value=1000, step=100)
        precio_venta = st.number_input("Precio de venta por flask (oro)", min_value=1.0, value=800.0, step=10.0)
        usar_costo_automatico = st.toggle("Calcular costo desde Sheets", value=True)
        flask_tipo   = st.selectbox("Tipo de flask", FLASK_TIPOS)
        n_sims       = st.slider("Iteraciones Monte Carlo", 500, 5000, N_SIMULACIONES, step=500)
        correr       = st.button("▶ Correr simulación", use_container_width=True, type="primary")

    if not sheet_id:
        st.info("👈 Ingresa el ID de tu Google Sheets en el panel izquierdo para comenzar.")
        st.markdown("""
        **¿Cómo obtengo el ID?**  
        Abre tu Sheets y copia la parte de la URL que está entre `/d/` y `/edit`.  
        Ejemplo: `https://docs.google.com/spreadsheets/d/**1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms**/edit`

        Midnight en vivo (Google Sheets): 1pwWE1pZIg_rVWy8ebC7gGD8hUDRPIbt86b9OkEIr5bQ
        """)
        return

    # ── Cargar datos ──────────────────────────────────────────────────────────
    try:
        client = conectar_sheets()
        with st.spinner("Leyendo datos del Google Sheets..."):
            df_data   = leer_hoja(client, sheet_id, "DATA")
            df_prices = leer_hoja(client, sheet_id, "PRICES")
            df_time   = leer_hoja(client, sheet_id, "TIME")
    except Exception as e:
        st.error(f"Error al conectar con Google Sheets: {e}")
        st.info("Verificá que el archivo credentials.json esté en la misma carpeta y que hayas compartido el Sheets con el client_email.")
        return

    data_parsed   = parsear_data(df_data)
    precios_dict  = parsear_precios(df_prices)
    time_df       = parsear_time(df_time)

    # ── Métricas rápidas de datos históricos ─────────────────────────────────
    st.subheader("📊 Datos históricos — Hoja DATA")
    col1, col2, col3, col4 = st.columns(4)
    if not data_parsed.empty:
        ratio_medio = data_parsed["RATIO"].mean()
        ratio_std   = data_parsed["RATIO"].std()
        total_lotes = len(data_parsed)
        total_out   = data_parsed["OUT"].sum()
        col1.metric("Lotes registrados", f"{total_lotes}")
        col2.metric("Ratio medio (OUT/BATCH)", f"{ratio_medio:.3f}")
        col3.metric("Desv. estándar ratio", f"{ratio_std:.4f}")
        col4.metric("Total unidades producidas", f"{total_out:,.0f}")
    else:
        st.warning("No se pudieron leer datos de la hoja DATA.")

    # ── Gráfica distribución histórica ───────────────────────────────────────
    if not data_parsed.empty:
        fig_hist = px.histogram(
            data_parsed,
            x="RATIO",
            nbins=20,
            title="Distribución del ratio OUT/BATCH (datos reales)",
            labels={"RATIO": "Ratio OUT/BATCH", "count": "Frecuencia"},
            color_discrete_sequence=["#4F8EF7"],
        )
        fig_hist.add_vline(
            x=ratio_medio, line_dash="dash", line_color="red",
            annotation_text=f"Media: {ratio_medio:.3f}",
        )
        st.plotly_chart(fig_hist, use_container_width=True)

    st.divider()

    # ── Mapa de calor TIME ────────────────────────────────────────────────────
    st.subheader("🕐 Mapa de calor de ventas — Hoja TIME")
    if not time_df.empty:
        pivot = time_df.pivot_table(index="dia", columns="hora", values="ventas", aggfunc="mean")
        orden_dias = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        pivot = pivot.reindex([d for d in orden_dias if d in pivot.index])

        fig_heat = px.imshow(
            pivot,
            labels={"x": "Hora del día", "y": "Día", "color": "Ventas promedio"},
            title="Ventas promedio por día y hora (oro transaccionado)",
            color_continuous_scale="RdYlGn",
            aspect="auto",
        )
        st.plotly_chart(fig_heat, use_container_width=True)

        # Resumen textual para Gemini
        if not pivot.empty:
            mejor_dia        = pivot.sum(axis=1).idxmax()
            mejor_hora       = int(pivot.mean(axis=0).idxmax())
            segundo_mejor    = pivot.sum(axis=1).nlargest(2).index[1]
            horas_top        = pivot.mean(axis=0).nlargest(3).index.tolist()
            resumen_time = (
                f"Mejor día: {mejor_dia} (volumen acumulado más alto). "
                f"Segundo mejor día: {segundo_mejor}. "
                f"Top 3 horas con mayor volumen promedio: {horas_top[0]}:00, "
                f"{horas_top[1]}:00 y {horas_top[2]}:00 (hora del servidor). "
                f"Patrón general: mayor actividad entre las {min(horas_top)}:00 y las {max(horas_top)}:00."
            )
        else:
            resumen_time = "Datos de TIME no disponibles."
    else:
        st.warning("No se pudieron leer datos de la hoja TIME.")
        resumen_time = "Datos de TIME no disponibles."

    st.divider()

    # ── Simulación Monte Carlo ────────────────────────────────────────────────
    st.subheader("🎲 Simulación Monte Carlo")

    if usar_costo_automatico and precios_dict:
        costo_mat = calcular_costo_real(precios_dict, batch_size)
        st.sidebar.metric("Costo calculado automáticamente", f"{costo_mat:,.0f} oro")
    else:
        costo_mat = st.sidebar.number_input("Costo manual por lote (oro)", min_value=1.0, value=700.0, step=10.0)
    
    if correr:
        with st.spinner(f"Corriendo {n_sims} iteraciones..."):
            resultados = simular_monte_carlo(batch_size, precio_venta, costo_mat, n_sims)

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Utilidad media por lote", f"{resultados['media_utilidad']:,.1f} oro")
        col2.metric("Output medio", f"{resultados['media_output']:,.1f} uds")
        col3.metric("Utilidad / hora", f"{resultados['utilidad_por_hora']:,.1f} oro/h")
        col4.metric("Tiempo optimizado", f"{resultados['tiempo_optimizado_h']} h")
        
        col5, col6 = st.columns(2)
        col5.metric("Tiempo sin optimizar", f"{resultados['tiempo_base_h']} h",
                    delta=f"-{resultados['ahorro_h']} h ahorradas",
                    delta_color="normal")
        col6.metric("Ahorro por Crafting Speed", f"{resultados['ahorro_pct']}%")

        # Convergencia de la media móvil
        serie    = np.array(resultados["serie"])
        media_mv = np.cumsum(serie) / np.arange(1, len(serie) + 1)
        fig_conv = go.Figure()
        fig_conv.add_trace(go.Scatter(
            y=serie, mode="lines", name="Utilidad por iteración",
            line=dict(color="#4F8EF7", width=0.5), opacity=0.4,
        ))
        fig_conv.add_trace(go.Scatter(
            y=media_mv, mode="lines", name="Media móvil (convergencia)",
            line=dict(color="#E8593C", width=2),
        ))
        fig_conv.update_layout(
            title="Convergencia de la simulación Monte Carlo",
            xaxis_title="Iteración",
            yaxis_title="Utilidad (oro)",
        )
        st.plotly_chart(fig_conv, use_container_width=True)

        # Histograma de utilidades
        fig_util = px.histogram(
            x=serie, nbins=50,
            title="Distribución de utilidades simuladas",
            labels={"x": "Utilidad por lote (oro)", "count": "Frecuencia"},
            color_discrete_sequence=["#1D9E75"],
        )
        fig_util.add_vline(
            x=resultados["media_utilidad"], line_dash="dash", line_color="red",
            annotation_text=f"Media: {resultados['media_utilidad']:,.0f}",
        )
        fig_util.add_vline(
            x=resultados["p5"], line_dash="dot", line_color="orange",
            annotation_text="P5",
        )
        fig_util.add_vline(
            x=resultados["p95"], line_dash="dot", line_color="orange",
            annotation_text="P95",
        )
        st.plotly_chart(fig_util, use_container_width=True)

        st.divider()

        # ── Análisis con Gemini ───────────────────────────────────────────────
        st.subheader("🤖 Análisis y recomendaciones — Gemini IA")
        pdf_bytes = cargar_pdf_local()
        if pdf_bytes:
            st.info(f"📄 PDF cargado: {len(pdf_bytes) / 1024:.1f} KB")
        else:
            st.warning("⚠️ PDF no encontrado en assets/informe_midnight.pdf")
        with st.spinner("Consultando a Gemini..."):
            try:
                #analisis = analizar_con_gemini(resultados, precios_dict, resumen_time, pdf_bytes=pdf_bytes) 
                pdf_bytes = cargar_pdf_local()
                analisis = analizar_con_gemini(resultados, precios_dict, resumen_time, batch_size=batch_size, pdf_bytes=pdf_bytes)
                st.success("✅ Análisis completado")
                st.markdown(analisis)

                # Guardar para el documento del proyecto
                with st.expander("📋 Ver texto completo para incluir en el informe"):
                    st.code(analisis, language=None)
            except Exception as e:
                st.error(f"Error al consultar Gemini: {e}")
                st.info("Verificá que GEMINI_API_KEY esté correctamente en el archivo .env")
    else:
        st.info("Ajustá los parámetros en el panel izquierdo y presioná **▶ Correr simulación**.")

    # ── Precios actuales ──────────────────────────────────────────────────────
    st.divider()
    st.subheader("💰 Precios actuales — Hoja PRICES")
    
    if precios_dict:
        filas = []
        for mat, info in precios_dict.items():
            filas.append({
                "Material": mat,
                "Precio unitario (oro)": info["precio_unitario"],
                "Qty por lote": info["qty_por_lote"],
                "Costo total (oro)": info["costo_total"]
            })
        df_precios_viz = pd.DataFrame(filas)
        st.dataframe(df_precios_viz, use_container_width=True, hide_index=True)
        st.metric("💰 Costo total de materiales por unidad producida", 
                  f"{sum(v['costo_total'] for v in precios_dict.values()):,.2f} oro")
    else:
        st.warning("No se encontraron precios en la hoja PRICES.")

    st.caption("Midnight IA · Modelos y Simulación · UNAL 2026")


if __name__ == "__main__":
    main()
