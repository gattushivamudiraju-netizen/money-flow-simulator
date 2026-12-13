"""Safety net for dashboard sections.

guard("River") wraps one part of a page: if it raises an ordinary error (bad data from a provider, a
network hiccup, an unexpected value), that part shows a short warning and the rest of the app keeps
working. It tries again by itself on the next refresh.

Streamlit's own page controls (st.rerun, st.stop, fragment reruns) are BaseException subclasses, so they
pass through untouched.
"""
from __future__ import annotations

import functools
import time
import traceback

ERRORS: list[dict] = []          # the most recent problems, newest last (shown in the sidebar)
MAX_ERRORS = 20


def guard(label: str):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception as exc:                       # never BaseException: let Streamlit control pass
                ERRORS.append({"at": time.time(), "where": label, "error": f"{type(exc).__name__}: {exc}"[:300],
                               "trace": traceback.format_exc()[-2000:]})
                del ERRORS[:-MAX_ERRORS]
                try:
                    import streamlit as st
                    st.warning(f"⚠️ **{label}** couldn't be shown this time ({type(exc).__name__}). "
                               "The rest of the app keeps working, and it tries again on the next refresh.")
                    with st.expander("Details (for fixing)"):
                        st.code(traceback.format_exc()[-2000:])
                except Exception:
                    pass
                return None
        return wrapper
    return deco
