"""Historical bar sources.

Every source answers one window per ``fetch`` and classifies its own failures as
:class:`~src.veda.exceptions.SourceUnavailable`; see
:mod:`src.veda.ingest.sources.coinbase`.
"""
