"""Pick the broker adapter named in config.yaml -> broker.name."""
from .base import Broker, LiveTradingRefused

ADAPTERS = {
    "sim": ("brokers.sim", "SimBroker"),
    "alpaca": ("brokers.alpaca_broker", "AlpacaBroker"),
    "tradier": ("brokers.tradier_broker", "TradierBroker"),
    "ibkr": ("brokers.ibkr_broker", "IBKRBroker"),
}


def get_broker(cfg: dict) -> Broker:
    import importlib

    name = (cfg.get("broker") or {}).get("name", "sim")
    if name not in ADAPTERS:
        raise ValueError(f"Unknown broker {name!r}. Choose one of {sorted(ADAPTERS)}.")
    module, cls = ADAPTERS[name]
    return getattr(importlib.import_module(module), cls)(cfg)


__all__ = ["get_broker", "Broker", "LiveTradingRefused", "ADAPTERS"]
