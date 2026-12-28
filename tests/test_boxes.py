import ctypes

import pypdfium2 as pdfium
import pypdfium2.raw as c
import pytest

from labelproof.boxes import drawn_boxes


def make(path, bars, color=(0, 0, 0)):
    doc = pdfium.PdfDocument.new()
    page = doc.new_page(612, 792)
    for x0, y0, x1, y1 in bars:
        r = c.FPDFPageObj_CreateNewRect(x0, y0, x1 - x0, y1 - y0)
        c.FPDFPageObj_SetFillColor(r, *color, 255)
        c.FPDFPath_SetDrawMode(r, c.FPDF_FILLMODE_ALTERNATE, 0)
        c.FPDFPage_InsertObject(page, r)
    t = c.FPDFPageObj_NewTextObj(doc, b"Helvetica", 12)
    c.FPDFText_SetText(t, ctypes.cast((ctypes.c_ushort * 9)(*map(ord, "Suicidal"), 0), ctypes.POINTER(ctypes.c_ushort)))
    c.FPDFPageObj_Transform(t, 1, 0, 0, 1, 60, 650)
    c.FPDFPage_InsertObject(page, t)
    page.gen_content()
    doc.save(str(path))
    return path


TOP, BOTTOM = (40, 700, 570, 703), (40, 600, 570, 603)
LEFT, RIGHT = (40, 600, 43, 703), (567, 600, 570, 703)


def test_closed_box_is_found(tmp_path):
    assert drawn_boxes(make(tmp_path / "a.pdf", [TOP, BOTTOM, LEFT, RIGHT])) == [{"page": 1, "text": "Suicidal"}]


def test_box_that_runs_on_to_the_next_page(tmp_path):
    assert drawn_boxes(make(tmp_path / "a.pdf", [TOP, LEFT, RIGHT]))


@pytest.mark.parametrize("bars,color", [([TOP, BOTTOM], (0, 0, 0)), ([TOP, LEFT], (0, 0, 0)),
                                        ([TOP, BOTTOM, LEFT, RIGHT], (255, 255, 255))])
def test_rules_and_white_backgrounds_are_not_boxes(tmp_path, bars, color):
    assert drawn_boxes(make(tmp_path / "a.pdf", bars, color)) == []
