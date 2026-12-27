"""Build the menu dialog and installer with python spss_ext/build.py. Pass a directory to stage files only for testing."""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

HERE = Path(__file__).parent
ID = "STATSIDE_ASK"
TEXT = {
    f"{ID}_action.LABEL": "问 AI...", f"{ID}.LABEL": "问 AI",
    "hint.LABEL": "用一句话写想知道什么，例如：男生和女生的焦虑有差别吗？\\n回答和表格都写在查看器里。",
    "question.LABEL": "想知道什么：", "question_tooltip.LABEL": "写变量的中文名就行", "question_mnemonic.VALUE": "Q",
    "first.LABEL": "第一次用这份问卷时填",
    "confirm.LABEL": "查看器里列出的设置我核对过了", "confirm_tooltip.LABEL": "核对一次就会记住，以后不用再勾", "confirm_mnemonic.VALUE": "C",
    "source_vars.LABEL": "变量：", "source_vars_tooltip.LABEL": "", "source_vars_mnemonic.VALUE": "V",
    "reversed.LABEL": "反向题（认错了才选）：", "reversed_tooltip.LABEL": "选了就以这里为准", "reversed_mnemonic.VALUE": "R",
}


def _layout(col: int, row: int, width: int = 1, fill: str = "horizontal", weight: str = "0.0") -> str:
    return f'<Layout columnWeight="1.0" fill="{fill}" gridColumn="{col}" gridRow="{row}" gridWidth="{width}" rowWeight="{weight}"/>'


def _prop(name: str, syntax: str, rest: str) -> str:
    return (f'<Property description={quoteattr(TEXT[name + "_tooltip.LABEL"])} descriptionKey="{name}_tooltip.LABEL" label={quoteattr(TEXT[name + ".LABEL"])} '
            f'labelKey="{name}.LABEL" name="{name}" syntax={quoteattr(syntax)} {rest}/>')


def dialog() -> str:
    key = lambda n: f'mnemonic="{TEXT[n + "_mnemonic.VALUE"]}" mnemonicKey="{n}_mnemonic.VALUE" property="{n}"'
    note = lambda n, layout: f'<StaticText text={quoteattr(TEXT[n + ".LABEL"].replace(chr(92) + "n", chr(10)))} textKey="{n}.LABEL">{layout}</StaticText>'
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<Extension xmlns="http://spss.com/clementine/extensions" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" debug="false" version="1.0" xsi:schemaLocation="http://spss.com/clementine/extensions http://xml.spss.com/clementine/extensions/CLEFSpecificationFile.xsd">
<ExtensionDetails copyright="" description="" id="{ID}" label="" provider="statside" providerTag="statside" version="1.0"/>
<Resources><Bundle id="bundle1" path="{ID}" type="properties"/></Resources>
<CommonObjects><Actions><Action id="{ID}_action" imagePath="" label="{TEXT[ID + '_action.LABEL']}" labelKey="{ID}_action.LABEL"/></Actions></CommonObjects>
<UserInterface><Controls><MenuItem action="{ID}_action" actionIDToName="" installToGlobalCustomMenu="false" menuFrame="all" menuVersion="-1" offset="0" previousId="" showIcon="false" spssMenu="Analyze"/></Controls></UserInterface>
<Node id="{ID}" label="{TEXT[ID + '.LABEL']}" labelKey="{ID}.LABEL" type="modelBuilder">
<Properties>
<Property name="{ID}" syntax="STATSIDE ASK %%question%% %%confirm%% %%reversed%%."/>
<Property description="false" name="{ID}_modal"/>
{_prop("question", 'QUESTION="%%ThisValue%%"', 'defaultValue="" isRequired="true" valueType="string"')}
{_prop("confirm", "CONFIRM=YES±", 'defaultValue="false" valueType="boolean"')}
{_prop("source_vars", "%%ThisValue%%", 'isList="true" selectionPool="source_fields" valueType="field"')}
{_prop("reversed", "REVERSED=%%ThisValue%%", 'isList="true" selectionPool="source_fields" valueType="field"')}
</Properties>
<SelectionPool id="source_fields" type="fields"/>
<UserInterface><Tabs><Tab helpLink="" label=""><PropertiesPanel>
{note("hint", _layout(0, 0, 3))}
<TextBoxControl {key("question")}>{_layout(0, 1, 3)}</TextBoxControl>
{note("first", _layout(0, 2, 3))}
<CheckBoxControl labelAbove="true" {key("confirm")}>{_layout(0, 3, 3, "none")}</CheckBoxControl>
<SourceFieldsBrowser copyFields="false" mnemonic="V" mnemonicKey="source_vars_mnemonic.VALUE" property="source_vars" selectionPool="source_fields" storage="[real integer]">{_layout(0, 4, 1, "both", "1.0")}</SourceFieldsBrowser>
<MultiFieldChooserControl {key("reversed")} storage="[real integer]">{_layout(2, 4, 1, "both", "1.0")}</MultiFieldChooserControl>
</PropertiesPanel></Tab></Tabs></UserInterface>
</Node></Extension>
'''


def properties() -> str:
    """Java .properties files require ASCII here. Escape Chinese characters as \\uXXXX."""
    esc = lambda s: "".join(c if ord(c) < 128 else f"\\u{ord(c):04x}" for c in s)
    return "".join(f"{k}={esc(v)}\n" for k, v in TEXT.items())


def write(folder: Path) -> None:
    """Use the directory layout SPSS expects, with separate folders for the command and dialog."""
    ext, dlg = folder / "extensions", folder / "CustomDialogs" / ID
    ext.mkdir(parents=True, exist_ok=True)
    dlg.mkdir(parents=True, exist_ok=True)
    for f in (f"{ID}.xml", f"{ID}.py"):
        (ext / f).write_bytes((HERE / f).read_bytes())
    (dlg / f"{ID}.xml").write_text(dialog(), encoding="utf-8")
    for lang in ("", "_zh_CN", "_zh_TW"):
        (dlg / f"{ID}{lang}.properties").write_text(properties(), encoding="ascii")


MANIFEST = {
    "Name": "STATSIDE ASK", "Dialog-Specs": f"{ID}.spd", "Command-Specs": f"{ID}.xml", "Code-Files": f"{ID}.py",
    "Summary": "用一句话提问，SPSS 自动分析，回答写在查看器里", "Description": "菜单在“分析 → 问 AI”。要先双击一次 start.bat 装好本机的分析程序。",
    "Author": "statside", "Version": "1.0.0", "Product-Version": "24", "Date": "12/25/2026", "Product-Version-Maximum": "99",
    "Categories": "Extension Commands, Python", "Plugins": "Python", "Python-Version": "3",
}


def _manifest() -> bytes:
    """Limit lines to 72 bytes, start continuation lines with a space, and never split a multibyte character."""
    out = b""
    for k, v in MANIFEST.items():
        line = b""
        for c in f"{k}: {v}":
            if len(line) + len(c.encode()) > 70:
                out, line = out + line + b"\r\n", b" "
            line += c.encode()
        out += line + b"\r\n"
    return out


def package(target: Path) -> Path:
    """Build an SPSS extension bundle that installs on double-click and uninstalls from the Extensions menu without changing SPSS program files."""
    spd = io.BytesIO()
    with zipfile.ZipFile(spd, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{ID}.xml", dialog())
        for lang in ("", "_zh_CN", "_zh_TW"):
            z.writestr(f"{ID}{lang}.properties", properties())
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/MANIFEST.MF", _manifest())
        z.writestr(f"{ID}.spd", spd.getvalue())
        for f in (f"{ID}.xml", f"{ID}.py"):
            z.write(HERE / f, f)
    return target


if __name__ == "__main__":
    if len(sys.argv) > 1:
        write(Path(sys.argv[1]))
    else:
        print(package(HERE / "问AI.spe"))
