"""把编辑器要用到的素材图复制进 magia_save_editor/assets/。

运行后编辑器完全自包含，不再依赖 17G 游戏数据目录。

素材来源（APK 数据目录）：
  madomagi/resource/image_native/gift/item_gift_<giftId>.png
  madomagi/resource/image_native/chara/chara_<charaId>_h.png
  madomagi/resource/image_native/card/image/card_<cardId>_s.png
  madomagi/resource/image_native/memoria/memoria_<pieceId>_s.png
  magica/resource/image_web/item/main/<itemCode 小写>.png

用法：
  python tools/fetch_assets.py --data-root "H:/magia_server/io.kamihama.totentanz/files"
"""

import argparse
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = os.path.join(ROOT, "data", "catalog.json")
ASSETS = os.path.join(ROOT, "assets")


def load_catalog():
    with open(CATALOG, encoding="utf-8") as handle:
        return json.load(handle)


def copy_all(pairs):
    copied = 0
    missing = []
    for source, target in pairs:
        if not source or not os.path.isfile(source):
            missing.append(target)
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(source, target)
        copied += 1
    return copied, missing


def main(argv=None):
    parser = argparse.ArgumentParser(description="复制编辑器所需的素材图")
    parser.add_argument("--data-root", required=True, help="APK 数据目录（…/files）")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    root = args.data_root
    native = os.path.join(root, "madomagi", "resource", "image_native")
    # 道具图散在 item/ 的多个子目录里（main / event / gacha / reward / set / frame），
    # 只扫 main 会漏掉活动道具与扭蛋券。这里一次建全量索引，按文件名找。
    web = os.path.join(root, "magica", "resource", "image_web", "item")
    catalog = load_catalog()

    groups = []

    gift_pairs = []
    for gift_id in catalog["gifts"]:
        gift_pairs.append((os.path.join(native, "gift", "item_gift_%s.png" % gift_id),
                           os.path.join(ASSETS, "gifts", "%s.png" % gift_id)))
    groups.append(("gifts", gift_pairs))

    # chara_<id>_h.png 是命运宝石（デスティニージェム）图标，不是头像；
    # 头像统一用该角色卡的卡面 card_<cardId>_s.png（游戏内一览界面同样用卡面）。
    gem_pairs = []
    for chara_id in catalog["chara"]:
        gem_pairs.append((os.path.join(native, "chara", "chara_%s_h.png" % chara_id),
                          os.path.join(ASSETS, "gem", "%s.png" % chara_id)))
    groups.append(("gem", gem_pairs))

    card_pairs = []
    for card_id in catalog["cards"]:
        card_pairs.append((os.path.join(native, "card", "image", "card_%s_s.png" % card_id),
                           os.path.join(ASSETS, "cards", "%s.png" % card_id)))
    groups.append(("cards", card_pairs))

    piece_pairs = []
    for piece_id in catalog["pieces"]:
        piece_pairs.append((os.path.join(native, "memoria", "memoria_%s_s.png" % piece_id),
                            os.path.join(ASSETS, "pieces", "%s.png" % piece_id)))
    groups.append(("pieces", piece_pairs))

    # 道具图按文件名建索引。除了 image_web/item/ 下的子目录，
    # 再兜一层整个 image_web —— 有些活动道具不在 item/ 里。
    item_index = {}
    for base_dir, _dirs, files in os.walk(web):
        for name in files:
            if name.endswith(".png"):
                item_index.setdefault(name.lower(), os.path.join(base_dir, name))
    web_root = os.path.dirname(os.path.dirname(web))
    for base_dir, _dirs, files in os.walk(web_root):
        for name in files:
            if name.endswith(".png"):
                item_index.setdefault(name.lower(), os.path.join(base_dir, name))
    item_pairs = []
    for code in catalog["items"]:
        name = "%s.png" % code.lower()
        item_pairs.append((item_index.get(name),
                           os.path.join(ASSETS, "items", name)))
    groups.append(("items", item_pairs))

    legacy = os.path.join(ASSETS, "chara")
    if os.path.isdir(legacy):
        shutil.rmtree(legacy, ignore_errors=True)

    report = {}
    total_bytes = 0
    for name, pairs in groups:
        copied, missing = copy_all(pairs)
        folder = os.path.join(ASSETS, name)
        size = 0
        if os.path.isdir(folder):
            for entry in os.listdir(folder):
                path = os.path.join(folder, entry)
                if os.path.isfile(path):
                    size += os.path.getsize(path)
        total_bytes += size
        # copied 是本次新拷的；磁盘上已有的不重复计。
        # 这里再报一次「磁盘实际有多少」，避免滚动累加造成误读。
        on_disk = 0
        if os.path.isdir(folder):
            on_disk = len([e for e in os.listdir(folder) if e.endswith(".png")])
        report[name] = {"total": len(pairs), "copied": copied,
                        "missing": len(missing), "onDisk": on_disk,
                        "bytes": size, "missingSample": missing[:10]}
        print("%-8s 复制 %4d / %4d，缺失 %3d，%.1f MB" % (name, copied, len(pairs), len(missing), size / 1048576.0))

    with open(os.path.join(ROOT, "data", "assets.json"), "w", encoding="utf-8") as handle:
        json.dump({"generated": True, "dataRoot": os.path.abspath(root), "groups": report},
                  handle, ensure_ascii=False, indent=1)
    print("总计 %.1f MB -> %s" % (total_bytes / 1048576.0, ASSETS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
