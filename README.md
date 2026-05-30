# Midnight IA — Dashboard de Simulación con IA

Dashboard interactivo para la validación y análisis del modelo de producción de flasks en World of Warcraft: Legion, desarrollado como evaluación final del curso **Modelos y Simulación** de la Universidad Nacional de Colombia.

## Descripción

El sistema integra tres componentes principales:

- **Simulación Monte Carlo**: modela la producción de lotes de flasks considerando las distribuciones empíricas calibradas de Multicraft (media 2.93) y Resourcefulness (5.04% por componente real, no el 15% nominal del juego).
- **Cadena de Markov**: representa la transición de materiales entre 5 estados (E0=Inventario → E1=Crafting → E2=Resourcefulness → E3=Multicraft → E4=Flask terminado).
- **IA Generativa (Gemini 2.5 Flash)**: valida los resultados de la simulación, detecta anomalías estadísticas y genera recomendaciones de compra/venta en tiempo real.

Los datos se leen directamente desde **Google Sheets (Midnight)** en tiempo real, lo que permite que cualquier cambio en los precios o datos históricos se refleje inmediatamente en el análisis.

---

## Cómo correr el proyecto

### Opción A — Streamlit Cloud (sin instalar nada)

Accede directamente desde cualquier navegador:  
[agente-midnight.streamlit.app](https://agente-midnight-fpswizgukrnmfvzxpihw4y.streamlit.app/)

### Opción B — Local

**Requisitos:** Python 3.9 o superior instalado.

1. Clona o descarga el repositorio
2. Coloca el archivo `credentials.json` de Google Cloud en la carpeta del proyecto
3. Crea un archivo `.env` con tu API key de Gemini:
   ```
   GEMINI_API_KEY=tu_api_key_aqui
   ```
4. Instala las dependencias:
   ```bash
   pip install -r requirements.txt
   ```
5. Corre el dashboard:
   ```bash
   streamlit run app.py
   ```

---

## Estructura del proyecto

```
midnight-ia/
    app.py                  ← Código principal del dashboard
    requirements.txt        ← Dependencias Python
    README.md               ← Este archivo
    credentials.json        ← Credenciales Google Cloud (solo local, NO subir a GitHub)
    .env                    ← API keys (solo local, NO subir a GitHub)
    assets/
        MS - TERCERA ENTREGA - GRUPO 9 (1).pdf   ← Informe del proyecto
```

---

## Configuración para Streamlit Cloud

En **Manage app → Secrets** agregar:

```toml
[gcp_service_account]
type = "service_account"
project_id = "midnight-ia-497722"
private_key_id = "..."
private_key = "-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----\n"
client_email = "midnight-ia@midnight-ia-497722.iam.gserviceaccount.com"
client_id = "..."
auth_uri = "https://accounts.google.com/o/oauth2/auth"
token_uri = "https://oauth2.googleapis.com/token"

GEMINI_API_KEY = "tu_api_key_aqui"
```

---

## Datos utilizados

| Fuente | Descripción |
|--------|-------------|
| Google Sheets Midnight — PRICES | Precios en tiempo real de materias primas y productos |
| Google Sheets Midnight — DATA | Histórico de 144 lotes de producción real |
| Google Sheets Midnight — TIME | Mapa de calor de ventas por hora y día del último mes |
| Undermine Exchange | Referencia de precios históricos del mercado |

---

## Parámetros del modelo

| Parámetro | Valor empírico | Valor nominal (juego) |
|-----------|---------------|----------------------|
| Multicraft media | 2.93 | — |
| Resourcefulness por componente | 5.04% | 15% |
| Iteraciones Monte Carlo | 1000 | — |
| Estados Cadena de Markov | 5 (E0–E4) | — |

---

## Autores

- Manuel Federico Castro Suárez
- Santiago Daza Yepes
- Brayan Camilo Gamba Herrera
- Miranda Martínez Pardo
- Gonzalo Rodríguez Bohórquez

**Docente:** Juan Carlos Aldana Bernal  
**Curso:** Modelos y Simulación — Universidad Nacional de Colombia  
**Fecha:** Mayo 2026
