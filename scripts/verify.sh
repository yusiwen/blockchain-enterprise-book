#!/usr/bin/env bash
# 这本书唯一的验证入口。任一步失败则非零退出。
#   bash scripts/verify.sh              五步，秒级
#   bash scripts/verify.sh --no-build   跳过 mdbook（没有工具链时）
#
# 自测排第一：一个安静地失去报错能力的检查器，会让它后面每一步都报「通过」。

set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

FAIL=0
FAILED_STEPS=""
SKIPPED=""

run() {
  local name="$1"; shift
  echo
  echo "== ${name} =="
  if "$@"; then
    return 0
  fi
  echo "[FAIL] ${name}"
  FAIL=1
  FAILED_STEPS="${FAILED_STEPS}${name}; "
}

# PYTHONPATH 可能是别的解释器的 site-packages（这台机器上曾把 PIL 的 3.14 构建产物
# 塞给 3.12 用）。剥掉它，否则环境故障会被误报成内容故障。
run "gate selftest"   env -u PYTHONPATH python3 scripts/gate.py --selftest
run "quality gate"    env -u PYTHONPATH python3 scripts/gate.py --quiet
run "counts"          env -u PYTHONPATH python3 scripts/probe.py --quiet
run "labs"            env -u PYTHONPATH python3 scripts/labs_smoke.py --quiet
# 六个 Lab 各自独立；这一步把它们装成的那条链跑一遍（建链 → 出块 → 重放比对
# 两个根 → 三项故意破坏）。它比 labs 慢一点，但是唯一验证「接起来还对」的地方。
run "minichain"       env -u PYTHONPATH python3 scripts/minichain_smoke.py --quiet
# 十个业务 Lab 各自独立；这一步把三个场景接成一条时间线（开票→拆分→贴现→违约→
# 对账→碳核算→判定），并检查每一步的断言。它验证的是「接起来还成立」，不是「单点能跑」。
run "scenario"        env -u PYTHONPATH python3 -m scenario.run --quiet

MDBOOK="$(command -v mdbook || true)"
if [ -z "${MDBOOK}" ]; then
  MDBOOK="$(ls /nix/store/*-mdbook-0.5*/bin/mdbook 2>/dev/null | head -1)"
fi
if [ "${1:-}" = "--no-build" ]; then
  echo
  echo "== mdbook build =="
  echo "[SKIP] 按 --no-build 跳过 —— 站点构建没有被验证"
  SKIPPED="${SKIPPED}mdbook build; footnote links; "
elif [ -n "${MDBOOK}" ] && [ -x "${MDBOOK}" ]; then
  run "mdbook build" "${MDBOOK}" build
  # mdBook 的 404.html 用相对路径引用 css/js，而 GitHub Pages 在每个缺失的深层
  # 路径上都回这一页，浏览器按被请求的目录解析相对路径 → 深层 404 没有样式。
  # site-url 改不了它（0.5.4 的 404 模板不读），所以构建后统一改成绝对路径。
  run "404 paths"    env -u PYTHONPATH python3 scripts/fix404.py --quiet
  # 预处理器把 {Rn} 变成页脚注、给附录 C 注入锚点；这一段核对每个脚注链接都能落地。
  # 它必须在 build 之后跑：校验的对象是构建产物，不是源文件。
  run "footnote links" env -u PYTHONPATH python3 scripts/mdbook_refs.py --check
else
  echo
  echo "== mdbook build =="
  echo "[SKIP] mdbook not found —— 站点构建没有被验证"
  SKIPPED="${SKIPPED}mdbook build; footnote links; "
fi

echo
if [ -n "${SKIPPED}" ]; then
  echo "not verified by this run: ${SKIPPED}"
fi
if [ "${FAIL}" -ne 0 ]; then
  echo "verify FAILED: ${FAILED_STEPS}"
  exit 1
fi
echo "all checks passed"
