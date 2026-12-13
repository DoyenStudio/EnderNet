# coding=utf-8
"""生成 MEI 配方页（`endernet_rp/ui/endernet/mei_recipes/`）：每台生产机器一页，外加一份共用部件。

做法照 SkyblueTech 的 MEI 配方行（`.claude/ui-review/tools/gen_mei_recipes.py`）：配方行不手写，
由一份版式数据生成；部件取机器界面里同一套（能量条、进度箭头 / 闪电 / 火焰的贴图与控件），物品格
换成 MEI 的 20 × 20，悬停说明走 MEI 的格子悬停。版式（尺寸、位置、每台机器几格、用哪个进度部件）
写在 `client/mei.py` 的 `ROW_LAYOUTS` 一处，脚本按同样的控件名找控件。

版式两种（作者 11-17：压印机三种模式留在同一页，配方行要紧凑并保留文字；2026-11-18：压印机同机器界面
改成原料竖排，按钮条放到下方横排）：
- 横排（充能器、发电机）：「文字行 + 格子行」，尺寸照 MEI 自己的燃料页，按钮竖排在右边；
- 竖排（压印机、灌注器）：原料三格竖排、主料在中间正对进度，文字行在右上，按钮横排在下面（照 MEI 切石机页）。
不耗 EN 的机器（灌注器）没有能量条。

产物：
    endernet_rp/ui/endernet/mei_recipes/recipe_common.json        共用部件（endernet_recipe_common）
    endernet_rp/ui/endernet/mei_recipes/<机器>_recipes.json       每台机器一页（endernet_<机器>_recipes）
    endernet_rp/ui/_ui_defs.json                                  登记（mei_recipes 下没生成的一并撤掉）

用法：
    py -3.11 scripts/gen_mei_recipes.py           生成
    py -3.11 scripts/gen_mei_recipes.py --check   只核对产物是否最新
"""

import argparse
import io
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_ROOT = os.path.join(REPO, "endernet_bp", "endernet_scripts")
RP = os.path.join(REPO, "endernet_rp")
UI_DIR = "ui/endernet/mei_recipes"
UI_DEFS = os.path.join(RP, "ui", "_ui_defs.json")
#: 进度部件的尺寸从机器界面的共用部件里读（`gen_production_ui.py` 的产物）
PRODUCTION_COMMON = os.path.join(RP, "ui", "endernet", "production", "common.json")
PRODUCTION_NS = "endernet_production_common"

if SCRIPTS_ROOT not in sys.path:
    sys.path.insert(0, SCRIPTS_ROOT)

from endernet.client.mei import (  # noqa: E402
    BUTTON_COL_WIDTH,
    DIALOG_MARGIN,
    GAP,
    PAD,
    ROW_LAYOUTS,
    SLOT_SIZE,
    TEXT_Y,
)
from endernet.client.ui.shared.production_gauges import ENERGY_PURPLE  # noqa: E402

COMMON_PAGE = "recipe_common"
COMMON_NS = "endernet_" + COMMON_PAGE
#: 物品格与悬停压在进度部件上面（照 MEI 自己的页：格子 8、悬停 9）
SLOT_LAYER = 10
HOVER_LAYER = 9
GAUGE_DIR = "textures/endernet/ui/production/skybluetech/"


class GenError(Exception):
    pass


def placed(x, y, **extra):
    control = {"anchor_from": "top_left", "anchor_to": "top_left", "offset": [x, y]}
    control.update(extra)
    return control


def progress_sizes():
    """机器界面里进度部件的尺寸：`{控件名: (宽, 高)}`。"""
    with io.open(PRODUCTION_COMMON, encoding="utf-8") as handle:
        common = json.load(handle)
    sizes = {}
    for key, value in common.items():
        name = key.split("@", 1)[0]
        if isinstance(value, dict) and isinstance(value.get("size"), list):
            sizes[name] = tuple(value["size"])
    return sizes


def common_document():
    """共用部件：底图（MEI 的配方底图）、能量条（机器界面的刻度与紫色填充）、悬停、文字行。"""
    return {
        "namespace": COMMON_NS,
        "background": {
            "type": "image",
            "layer": 1,
            "texture": "textures/ui/mei/recipe/recipe_bg",
        },
        "info_hover@mei_common.slot_base": {
            "$binding_name_prefix|default": "mei_ui.recipe.power",
            "size": ["100%", "100%"],
            "controls": [
                {"overlay@mei_common.slot_overlay": {
                    "$overlay_btn_control": "mei_common.slot_overlay_button_flat"}},
            ],
        },
        # 尺寸由每页的实例给（`RowLayout.energy_bar`）
        "energy_meter": {
            "type": "panel",
            "layer": 1,
            "controls": [
                {"bar": {
                    "type": "panel",
                    "size": ["100%+-2px", "100%+-2px"],
                    "layer": 1,
                    "controls": [
                        {"bg": {
                            "type": "image",
                            "texture": GAUGE_DIR + "energy/classic_track",
                            "tiled": "y",
                            "layer": 1,
                            "keep_ratio": False,
                        }},
                        {"mask": {
                            "type": "image",
                            "texture": GAUGE_DIR + "energy/orig_fill_rose",
                            "color": list(ENERGY_PURPLE),
                            "anchor_from": "bottom_middle",
                            "anchor_to": "bottom_middle",
                            "size": ["100%", "100%"],
                            "layer": 2,
                            "keep_ratio": False,
                        }},
                    ],
                }},
                {"frame": {
                    "type": "image",
                    "texture": GAUGE_DIR + "frame_empty_slim",
                    "nineslice_size": 1,
                    "layer": 3,
                    "keep_ratio": False,
                    "fill": True,
                }},
                {"info@%s.info_hover" % COMMON_NS: {"layer": 4}},
            ],
        },
        "mode_label": {
            "type": "label",
            "size": ["default", "default"],
            "layer": 3,
            "color": [0.25, 0.25, 0.25],
            "font_type": "default",
            "font_scale_factor": 0.8,
            "localize": False,
            "shadow": False,
            "enable_profanity_filter": False,
            "text": "",
        },
    }


def item_slot(x, y, prefix):
    return {
        "type": "panel",
        "anchor_from": "top_left",
        "anchor_to": "top_left",
        "offset": [x, y],
        "size": [SLOT_SIZE, SLOT_SIZE],
        "layer": SLOT_LAYER,
        "controls": [{"0@mei_common.item_panel": {"$binding_name_prefix": prefix}}],
    }


def page_document(layout, sizes):
    """一台机器的配方页。原料从能量条右边起：横排时相贴成一行（MEI 的 20 间距），竖排时主料（输入 0）
    在中间、副料 1 / 2 在上 / 下（照机器界面）。进度部件与两边隔 `GAP`、竖向与主料格居中，产物格
    在最后；文字行横排时在格子上面，竖排时在原料列右边的上方。"""
    if layout.progress not in sizes:
        raise GenError("%s: 机器界面里没有进度部件 %s" % (layout.machine, layout.progress))
    namespace = layout.namespace
    content_w, content_h = layout.size
    body_x = layout.body_x
    body = []
    if layout.stacked:
        rows = (layout.slot_y, layout.slot_y - SLOT_SIZE, layout.slot_y + SLOT_SIZE)
        if layout.inputs > len(rows):
            raise GenError("%s: 竖排最多 %d 格原料" % (layout.machine, len(rows)))
        for index in range(layout.inputs):
            body.append({"input%d" % index: item_slot(body_x, rows[index], "mei_ui.recipe.input%d" % index)})
        x = body_x + SLOT_SIZE
        text_x = x + GAP
    else:
        x = body_x
        for index in range(layout.inputs):
            body.append({"input%d" % index: item_slot(x, layout.slot_y, "mei_ui.recipe.input%d" % index)})
            x += SLOT_SIZE
        text_x = body_x
    width, height = sizes[layout.progress]
    x += GAP
    y = layout.slot_y + (SLOT_SIZE - height) // 2
    body.append({"progress@%s.%s" % (PRODUCTION_NS, layout.progress): placed(x, y)})
    body.append({"progress_hover@%s.info_hover" % COMMON_NS: placed(
        x, y, size=[width, height], layer=HOVER_LAYER,
        **{"$binding_name_prefix": "mei_ui.recipe.progress"})})
    x += width + GAP
    if layout.output:
        body.append({"output": item_slot(x, layout.slot_y, "mei_ui.recipe.output0")})
        x += SLOT_SIZE
    if x + PAD > content_w:
        raise GenError("%s: 格子行宽 %d 超出内容区 %d" % (layout.machine, x + PAD, content_w))
    body.append({"mode@%s.mode_label" % COMMON_NS: placed(text_x, TEXT_Y)})
    energy_x, energy_y, energy_w, energy_h = layout.energy_bar
    controls = [{"background@%s.background" % COMMON_NS: {}}]
    if layout.powered:
        controls.append(
            {"power@%s.energy_meter" % COMMON_NS: placed(energy_x, energy_y, size=[energy_w, energy_h], layer=2)})
    controls.append({"body": {"type": "panel", "size": ["100%", "100%"], "layer": 2, "controls": body}})
    content = {
        "type": "panel",
        "size": [content_w, content_h],
        "layer": 1,
        "controls": controls,
    }
    panel_w, panel_h = layout.panel_size
    offset_x, offset_y = layout.wrapper_offset
    visual_left = (panel_w - content_w) / 2.0 + offset_x
    visual_right = visual_left + content_w + (0 if layout.horizontal_buttons else BUTTON_COL_WIDTH)
    if visual_left < DIALOG_MARGIN or visual_right > panel_w - DIALOG_MARGIN:
        raise GenError(
            "%s: 配方行水平范围 [%g, %g] 超出 MEI 对话框内框 [%d, %d]"
            % (layout.machine, visual_left, visual_right, DIALOG_MARGIN, panel_w - DIALOG_MARGIN)
        )
    if layout.horizontal_buttons:
        visual_top = offset_y
        visual_bottom = offset_y + content_h + 3 + 13
    else:
        visual_top = (panel_h - content_h) / 2.0 + offset_y
        visual_bottom = max(visual_top + content_h, visual_top + 56)
    if visual_top < 0 or visual_bottom > panel_h:
        raise GenError(
            "%s: 配方行竖直范围 [%g, %g] 超出整行高 %d"
            % (layout.machine, visual_top, visual_bottom, panel_h)
        )
    # 发电没有产物：MEI 的「导入样板」与「配方树」按钮都不给
    buttons = {
        "$plus_button_ignored": layout.generating,
        "$tree_button_ignored": layout.generating,
    }
    wrapper = {
        "type": "panel",
        "size": [content_w, content_h],
        "layer": 1,
        "controls": [{"content@%s.content_panel" % namespace: {}}],
    }
    if layout.horizontal_buttons:
        # 矮行按钮条横排在内容下面（照 SkyBlueTech MetalHammer / MEI 切石机页：内容贴顶留 2，按钮条挂在右下角下方）
        wrapper.update({
            "anchor_from": "top_middle",
            "anchor_to": "top_middle",
            "offset": list(layout.wrapper_offset),
        })
        wrapper["controls"].append({"buttons@mei_recipe_common.buttons_panel_horizontal": buttons})
    else:
        wrapper["offset"] = list(layout.wrapper_offset)
        wrapper["controls"].append({"buttons@mei_recipe_common.buttons_panel_vertical": buttons})
    return {
        "namespace": namespace,
        "PREVIEW@mei_recipe_common.preview": {
            "$recipe_content_template": namespace + ".content_panel"},
        "RECIPES_GRID@mei_recipe_common.recipes_grid": {
            "$recipe_ui_template": namespace + ".recipe"},
        "recipe@mei_recipe_common.recipe_panel": {
            "size": list(layout.panel_size),
            "controls": [{"wrapper": wrapper}],
        },
        "content_panel": content,
    }


def documents():
    """`{界面文件的相对路径: 文档}`。"""
    sizes = progress_sizes()
    result = {UI_DIR + "/" + COMMON_PAGE + ".json": common_document()}
    for layout in ROW_LAYOUTS:
        result[UI_DIR + "/" + layout.page + ".json"] = page_document(layout, sizes)
    return result


def dumps(document):
    return json.dumps(document, ensure_ascii=False, indent=4) + "\n"


def read_text(path):
    with io.open(path, encoding="utf-8") as handle:
        return handle.read()


def write_text(path, text):
    with io.open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def registered(defs, generated):
    """`_ui_defs` 的新清单：mei_recipes 下只留生成的；原清单是排好序的就照样排序。"""
    others = [entry for entry in defs if not entry.startswith(UI_DIR + "/")]
    entries = others + sorted(generated)
    return sorted(entries) if defs == sorted(defs) else entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只核对，不写文件")
    args = parser.parse_args()

    outputs = documents()
    failures = []
    folder = os.path.join(RP, *UI_DIR.split("/"))
    stale = sorted(name for name in (os.listdir(folder) if os.path.isdir(folder) else ())
                   if name.endswith(".json") and UI_DIR + "/" + name not in outputs)
    for relative, document in sorted(outputs.items()):
        path = os.path.join(RP, *relative.split("/"))
        text = dumps(document)
        current = read_text(path) if os.path.isfile(path) else None
        if current == text:
            continue
        if args.check:
            failures.append(relative)
        else:
            if not os.path.isdir(os.path.dirname(path)):
                os.makedirs(os.path.dirname(path))
            write_text(path, text)
    for name in stale:
        if args.check:
            failures.append("%s/%s（不再生成）" % (UI_DIR, name))
        else:
            os.remove(os.path.join(folder, name))

    defs = json.loads(read_text(UI_DEFS))
    wanted = registered(defs["ui_defs"], outputs)
    if wanted != defs["ui_defs"]:
        if args.check:
            failures.append("ui/_ui_defs.json 的 mei_recipes 登记")
        else:
            defs["ui_defs"] = wanted
            write_text(UI_DEFS, dumps(defs))

    if failures:
        raise SystemExit("MEI 配方页不是最新：\n  " + "\n  ".join(failures))
    print("MEI 配方页：%d 页 + 共用部件%s" % (len(ROW_LAYOUTS), "已是最新" if args.check else "已生成"))


if __name__ == "__main__":
    main()
