"""Dashboard inicial (Streamlit). Consome a API; nunca acessa o banco diretamente."""

import httpx
import streamlit as st

from app.core.config import get_settings

st.set_page_config(page_title="Global Flight Disruption Monitor", layout="wide")
st.title("Global Flight Disruption Monitor")

api = get_settings().api_base_url
try:
    health = httpx.get(f"{api}/health", timeout=5).json()
    st.success(f"API disponível (versão {health.get('version')}).")
except httpx.HTTPError as exc:
    st.error(f"API indisponível em {api}: {exc}")

st.info("A lista de alertas ativos aparecerá aqui quando o ciclo de alertas estiver implementado.")
