"""Keep server-rendered charts synchronized with Streamlit's native theme."""

import streamlit as st

# Streamlit updates component theme variables on a menu change. The chart render
# needs its own rerun on versions where that change only affects the frontend.
_theme_probe = st.components.v2.component(
    "matchlens_theme",
    html='<span hidden aria-hidden="true"></span>',
    css=":host { display: none; }",
    js="""
    export default ({ parentElement, data, setStateValue }) => {
        const probe = parentElement.querySelector("span");
        if (!probe) return;
        let last = data;
        function update() {
            const current = getComputedStyle(probe).colorScheme;
            if ((current === "light" || current === "dark") && current !== last) {
                last = current;
                setStateValue("scheme", current);
            }
        }
        // Emotion may update computed theme values without mutating the component DOM.
        update();
        const timer = window.setInterval(update, 400);
        return () => window.clearInterval(timer);
    };
    """,
)


def active_scheme() -> str:
    reported = st.context.theme.type
    result = _theme_probe(
        key="matchlens_theme",
        default={"scheme": None},
        data=st.session_state.get("matchlens_chart_scheme", reported),
        on_scheme_change=lambda: None,
    )
    scheme = result.scheme or reported
    st.session_state["matchlens_chart_scheme"] = scheme
    return scheme
