from harness.wcag import audit_text_contrast, contrast_ratio, parse_rgb


def test_contrast_ratio_known_values() -> None:
    assert parse_rgb("#fff") == (255, 255, 255)
    assert parse_rgb("rgb(0, 0, 0)") == (0, 0, 0)
    assert contrast_ratio("#000000", "#ffffff") == 21.0


def test_audit_uses_large_text_threshold() -> None:
    failures = audit_text_contrast(
        [
            {
                "selector": "p.copy",
                "text": "Texto",
                "color": "rgb(119, 119, 119)",
                "background": "rgb(255, 255, 255)",
                "font_size": 16,
                "bold": False,
            },
            {
                "selector": "h1.title",
                "text": "Título",
                "color": "rgb(119, 119, 119)",
                "background": "rgb(255, 255, 255)",
                "font_size": 28,
                "bold": True,
            },
        ]
    )
    assert [failure["selector"] for failure in failures] == ["p.copy"]
