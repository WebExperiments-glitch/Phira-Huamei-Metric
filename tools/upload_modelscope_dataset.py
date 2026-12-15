#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上传数据集到魔搭（dataset 类型，不是 model）。

⚠ 2026-12-14 教训：旧版 `modelscope.hub.push_to_hub.push_to_hub` 只能建 model，
   传上去会出现在「模型」列表里，profile?tab=dataset 看不到。
   新版 `modelscope_hub.HubApi` 支持 repo_type='dataset'，用 create_repo + upload_folder。
"""
import argparse
import os
import re
import sys

from modelscope_hub import HubApi, Visibility

REPO = "jfjijiogkijijg/phm-archive"


def token():
    p = os.path.expanduser("~/.modelscope/credentials/cookies")
    b = open(p, "rb").read().decode("utf-8", "replace")
    m = re.search(r"ms-[A-Za-z0-9_-]{20,}", b)
    if not m:
        raise RuntimeError("找不到 ms- token")
    return m.group(0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=None, help="要上传的本地目录")
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--delete-model", action="store_true",
                    help="删掉同名误建的 model 仓库")
    ap.add_argument("--create", action="store_true", help="创建 dataset 仓库")
    ap.add_argument("--message", default="Update P.H.M. archive dataset")
    ap.add_argument("--private", action="store_true")
    args = ap.parse_args()

    api = HubApi(token=token())
    repo_id = args.repo

    if args.delete_model:
        # 只删误建的 model 仓库（用户确认建错位置），dataset 不受影响
        try:
            api.delete_repo(repo_id, repo_type="model")
            print("[deleted] model repo %s" % repo_id, flush=True)
        except Exception as e:  # noqa: BLE001
            print("[delete-model] %s: %s" % (type(e).__name__, e), flush=True)

    if args.create:
        vis = Visibility.PRIVATE if args.private else Visibility.PUBLIC
        try:
            api.create_repo(repo_id, repo_type="dataset", visibility=vis)
            print("[created] dataset %s (%s)" % (repo_id, vis.name), flush=True)
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "already" in msg.lower() or "exist" in msg.lower():
                print("[exists] dataset %s 已存在" % repo_id, flush=True)
            else:
                print("[create] 失败: %s %s" % (type(e).__name__, msg[:200]), flush=True)
                return 1

    if args.dir:
        print("[upload] %s → dataset %s" % (args.dir, repo_id), flush=True)
        api.upload_folder(
            repo_id,
            repo_type="dataset",
            folder_path=args.dir,
            commit_message=args.message,
        )
        print("[done] https://modelscope.cn/datasets/%s" % repo_id, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
