import plotly.graph_objects as go

from mfs.theme import APP_CSS, fit_figure, is_mobile, register_plotly


def test_is_mobile():
    iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"
    android = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"
    ipad = "Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"
    mac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15"
    assert is_mobile({"User-Agent": iphone}) and is_mobile({"user-agent": android})
    assert not is_mobile({"User-Agent": ipad}) and not is_mobile({"User-Agent": mac})
    assert not is_mobile({}) and not is_mobile(None)                 # no browser info: desktop layout


def test_fit_figure_shrinks_only_on_phones():
    fig = go.Figure(layout=dict(height=720))
    assert fit_figure(fig, False).layout.height == 720
    small = fit_figure(go.Figure(layout=dict(height=720)), True)
    assert 260 <= small.layout.height < 720 and small.layout.dragmode is False


def test_theme_pieces():
    register_plotly()
    import plotly.io as pio
    assert "apple" in pio.templates.default
    assert "@media (max-width: 768px)" in APP_CSS and "-apple-system" in APP_CSS


def test_phone_keeps_room_for_the_price_axis():
    fig = go.Figure(layout=dict(height=720, margin=dict(l=8, r=86)))
    small = fit_figure(fig, True)
    assert small.layout.margin.l == 4 and 40 <= small.layout.margin.r <= 74      # tags on the right stay visible
    assert fit_figure(go.Figure(layout=dict(height=400)), True).layout.margin.r == 4


def test_template_has_quiet_axes():
    register_plotly()
    import plotly.io as pio
    t = pio.templates["apple"].layout
    assert t.xaxis.showgrid is False and t.yaxis.zeroline is False and t.xaxis.showspikes is True
