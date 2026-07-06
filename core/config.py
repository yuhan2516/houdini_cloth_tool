# -*- coding: utf-8 -*-
import json
import os
import io


PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(PACKAGE_DIR, "config")


def config_path(filename):
    return os.path.join(CONFIG_DIR, filename)


def load_json(path, default=None):
    if default is None:
        default = {}
    if not path or not os.path.exists(path):
        return default
    # utf-8-sig accepts both regular UTF-8 and files saved with a BOM by
    # Windows editors, while stripping the BOM before json.load sees it.
    with io.open(path, "r", encoding="utf-8-sig") as stream:
        return json.load(stream)


def save_json(path, data):
    folder = os.path.dirname(path)
    if folder and not os.path.exists(folder):
        os.makedirs(folder)
    with io.open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False, sort_keys=True)
