"""任务 231：投放区点击触发的 file input 冒泡守卫回归测试。

隐藏 file input 嵌在投放区内部时，投放区 click 处理器再触发 input.click()
会让 input 的 click 事件冒泡回投放区，形成无限递归（Maximum call stack size exceeded），
表现为点击投放区无反应。以下守卫必须保持在位。
"""
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


def test_party_list_drop_guard():
    js = _read("static/js/pages/party_list.js")
    assert "$('#impDrop').on('click', function (e)" in js
    assert "e.target.id === 'impFile'" in js
    assert "on('keydown'" in js


def test_party_development_drop_guard():
    js = _read("static/js/pages/party_development.js")
    assert "e.target === impFile" in js
    assert "impZone.addEventListener('keydown'" in js


def test_retired_persons_drop_guard():
    js = _read("static/js/pages/retired_persons.js")
    assert "e.target === fileInput" in js


def test_resident_list_drop_guard():
    js = _read("static/js/pages/resident_list.js")
    assert "e.target.id === 'importFileInput'" in js
    assert "$('#importDropZone')" in js
    assert "on('keydown'" in js


def test_certificate_drop_guard():
    js = _read("static/js/certificate_v2.js")
    assert "e.target === $('docxFileInput')" in js


def test_shared_wire_import_dropzone_guard():
    js = _read("static/js/app.js")
    assert "if (e.target === $input[0]) return;" in js
