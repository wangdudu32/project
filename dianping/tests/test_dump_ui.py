import sys
from pathlib import Path
from types import SimpleNamespace

import dump_ui


def test_dump_ui_respects_custom_path_and_xml_attribute_order(tmp_path, monkeypatch, capsys):
    xml = ('<hierarchy><node text="菜品 &amp; 价格" resource-id="menu"/>'
           '<node resource-id="checkout" text="结账"/></hierarchy>')
    phone = SimpleNamespace(dump_hierarchy=lambda: xml)
    monkeypatch.setattr(dump_ui.u2, "connect", lambda: phone)
    monkeypatch.chdir(tmp_path)
    target = Path("调试/门店/页面.xml")
    monkeypatch.setattr(sys, "argv", ["dump_ui.py", "--out", str(target)])

    dump_ui.main()

    assert target.read_bytes() == xml.encode("utf-8")
    assert not Path("output").exists()
    summary = capsys.readouterr().out
    assert "menu" in summary and "菜品 & 价格" in summary
    assert "checkout" in summary and "结账" in summary
