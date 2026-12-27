"""Test path variants and lookup by folder name or filename using only temporary folders."""

import os
import time
from pathlib import Path

import pytest

from statside import find


@pytest.fixture
def pc(tmp_path, monkeypatch):
    at = {k: tmp_path / k for k in ("桌面", "下载", "文档")}
    for p in at.values():
        p.mkdir()
    monkeypatch.setattr(find, "places", lambda: at)
    monkeypatch.setattr(find, "indexed", lambda: [])
    monkeypatch.setattr(find, "drives", lambda: [str(tmp_path)])
    return tmp_path


def put(root: Path, *names: str) -> None:
    for i, n in enumerate(names):
        p = root / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
        os.utime(p, (time.time() - 100 * i,) * 2)


@pytest.fixture
def deep(tmp_path):
    d = tmp_path / "我的 毕业论文（终稿）" / "数据  备份"
    put(d, "焦虑 问卷.xlsx", "焦虑 问卷2.xlsx", "说明.docx", "旧的.xls")
    return d


@pytest.mark.parametrize("write", [
    lambda p: p,
    lambda p: f'"{p}"',
    lambda p: f"帮我分析 {p} 谢谢",
    lambda p: f"“{p}”这个",
    lambda p: "\u202a" + p,
    lambda p: p.replace("\\", "/"),
    lambda p: "file:///" + p.replace("\\", "/").replace(" ", "%20"),
    lambda p: p.replace(":", "：").replace("\\", "、"),
    lambda p: p.replace("（", "(").replace("）", ")"),
    lambda p: " ".join(p.split()),
    lambda p: p.upper(),
    lambda p: p[:-5],
    lambda p: p[:-5] + " 帮我分析一下",
])
def test_any_way_of_writing_a_path(deep, write):
    q = write(str(deep / "焦虑 问卷.xlsx"))
    assert find.has_path(q) and [f.name for f in find.by_path(q).files] == ["焦虑 问卷.xlsx"]


@pytest.mark.parametrize("tail", ["", "\\", " 里的数据", "，帮我分析"])
def test_folder_path(deep, tail):
    assert [f.name for f in find.by_path(str(deep) + tail).files] == ["焦虑 问卷.xlsx", "焦虑 问卷2.xlsx"]


def test_wrong_path_says_where_it_broke(deep):
    r = find.by_path(str(deep / "焦虑 问卷3.xlsx"))
    assert not r.files and r.folder == deep and r.missing == "焦虑 问卷3.xlsx"  # Do not substitute a similar name.
    r = find.by_path(str(deep.parent / "没有" / "a.xlsx"))
    assert r.folder == deep.parent and r.missing == "没有"
    assert find.by_path(str(deep / "说明.docx")).other.name == "说明.docx"
    assert find.by_path(str(deep / "旧的.xls")).other.name == "旧的.xls"


def test_questions_are_not_paths():
    for q in ("男生和女生的焦虑有差别吗", "p<.05 是什么意思", "比较 A：B 两组", "Q3/Q7 是反向题"):
        assert not find.has_path(q)


@pytest.mark.parametrize("q", ["毕业论文", "打开毕业论文文件夹", "数据在桌面的毕业论文文件夹里", "帮我找一下毕业论文", "“毕业论文”"])
def test_folder_name(pc, q):
    put(pc, "桌面/毕业论文/问卷.xlsx", "下载/别的.xlsx")
    assert [f.name for f in find.by_name(q).files] == ["问卷.xlsx"]


def test_file_name_and_place(pc):
    put(pc, "桌面/焦虑问卷_326份.xlsx", "下载/焦虑问卷.xlsx", "文档/xwechat_files/id/msg/file/2026-12/焦虑问卷.sav", "下载/~$焦虑问卷.xlsx")
    assert len(find.by_name("焦虑问卷").files) == 2  # Prefer exact name matches.
    assert [find.where(f) for f in find.by_name("微信里的焦虑问卷").files] == ["微信"]
    assert [find.where(f) for f in find.by_name("下载").files] == ["下载"]
    assert len(find.recent()) == 3


def test_far_away_folder_is_found_by_walking_the_disk(pc):
    put(pc, "很深/a/b/c/d/e/课题/数据1.csv", "很深/a/空的/说明.docx")
    r = find.by_name("课题")
    assert [f.name for f in r.files] == ["数据1.csv"] and r.done
    r = find.by_name("空的")
    assert not r.files and r.folder.name == "空的"
    assert not find.by_name("根本没有").files


def test_not_this_one_looks_further(pc):
    put(pc, "桌面/论文/旧.xlsx", "很深/a/b/c/d/论文/新.xlsx")
    assert [f.name for f in find.by_name("论文").files] == ["旧.xlsx"]
    assert {f.name for f in find.by_name("论文", wide=True).files} == {"旧.xlsx", "新.xlsx"}


def test_both_formats_are_listed(pc):
    put(pc, "桌面/问卷.sav", "桌面/问卷.xlsx")
    assert [f.name for f in find.recent()] == ["问卷.sav", "问卷.xlsx"]
