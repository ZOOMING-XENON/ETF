"""Independent real-time quote service; no dependency on backtest or Streamlit."""
from .quotes import QuoteService, QuoteSnapshot, get_quote_service

__all__ = ["QuoteService", "QuoteSnapshot", "get_quote_service"]
