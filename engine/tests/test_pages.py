import os
from conftest import FIX
from pro_scripts.pages import render_pages, page_text, parse_sample_pages


def test_render_matches_builder_sample_character_for_character(sample_job):
    """The workspace page view must be exactly what the real builder prints (sample pages 5-7)."""
    r = render_pages(sample_job)
    want = parse_sample_pages(os.path.join(FIX, "sample_ufm_page.txt"))
    assert sorted(want) == [5, 6, 7]
    for pg, lines in want.items():
        got = page_text(r, pg)
        assert len(got) == 25
        for i, (g, w) in enumerate(zip(got, lines), 1):
            assert g == w, "p%d:%d\n got %r\nwant %r" % (pg, i, g, w)


def test_every_printed_line_has_its_source(sample_job):
    r = render_pages(sample_job)
    p5 = r["pages"][0]
    assert p5["page"] == 5 and p5["lines"][4]["src"] == "part01.txt:6"
    assert all(len(ln["text"]) <= 55 for p in r["pages"] for ln in p["lines"])
    # the (inaudible) answer opens page 7
    assert r["src_to_pl"]["part02.txt:1"] == [7, 1]
