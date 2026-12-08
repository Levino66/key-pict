#!/usr/bin/env python3
"""
Project CI: полезный сценарий «Ключ-Кадр» — аудит учебного банка карточек.

Что делает (реальная работа приложения, а не заглушка):
  1. Извлекает демо-банк карточек из фактического исходника site/index.html
     (тот же код makeSeeds(), что исполняется в браузере пользователя, запуск через Node).
  2. Эмулирует поисковый индекс приложения (нормализация + подстрочное вхождение) и
     считает покрытие типовыми учебными запросами («мяч», «пожар», «компас», ...).
  3. Прогоняет контентные проверки качества банка: уникальность id/фраз, полнота полей
     по типу задания, корректность пропусков «___», пар и вариантов multi, наличие иллюстраций.
  4. Строит баланс тем/типов и список рекомендаций (какие темы развить).
  5. Формирует проверяемые артефакты: report/audit.json (машинный), report/BANK_AUDIT.md
     (человекочитаемый отчёт) и report/cards.csv (выгрузка банка).

Использование: python3 tools/bank_audit.py [--out report]
Выход: 0 — критических ошибок нет; 1 — найдены критические проблемы данных (CI покраснеет).
"""
import argparse
import csv
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site" / "index.html"

NODE_EXTRACT = r"""
const fs = require('fs');
const html = fs.readFileSync(process.argv[1], 'utf8');
const m = html.match(/<script>([\s\S]*)<\/script>/);
if (!m) { console.error('NO_SCRIPT'); process.exit(2); }
const src = m[1];
function grabLine(prefix){ const i=src.indexOf(prefix); if(i<0) throw new Error('missing '+prefix); return src.slice(i, src.indexOf('\n', i)); }
function grabFn(name){
  const i = src.indexOf('function ' + name);
  if (i < 0) throw new Error('missing fn ' + name);
  let depth=0, started=false, inStr=null;
  for (let k=i;k<src.length;k++){
    const c=src[k];
    if(inStr){ if(c==='\\'){k++;continue;} if(c===inStr)inStr=null; continue; }
    if("'\"`".includes(c)){inStr=c;continue;}
    if(c==='{'){depth++;started=true;}
    else if(c==='}'){depth--; if(started&&depth===0) return src.slice(i,k+1);}
  }
  throw new Error('unbalanced '+name);
}
globalThis.norm = (0,eval)('(' + grabLine('const norm=').replace(/^const norm=/,'').replace(/;$/,'') + ')');
let _uid=0; globalThis.uid=()=>'x'+(++_uid);
(0,eval)(grabFn('defIll').replace('function defIll','globalThis.defIll = function'));
(0,eval)(grabFn('makeSeeds').replace('function makeSeeds','globalThis.makeSeeds = function'));
// defIll требует ILL/svgWrap — они объявлены внутри; упрощённо: возвращаем только rows, a svgWrap не вызывается в makeSeeds.
const records = makeSeeds();
console.log(JSON.stringify(records));
""".strip()

TOPICAL_QUERIES = [
    "мяч", "баскетбол", "волейбол", "футбол", "скакалка", "разминка", "зарядка",
    "пожар", "огнетушитель", "эвакуация", "аптечка", "противогаз", "компас",
    "север", "каска", "верёвка", "радиация", "101", "спасательный круг", "медаль",
]


def load_records():
    proc = subprocess.run(["node", "-e", NODE_EXTRACT, str(SITE)], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("Не удалось извлечь банк карточек из index.html:\n" + proc.stderr)
    return json.loads(proc.stdout.strip())


def norm(s):
    s = (s or "").lower().replace("ё", "е")
    return re.sub(r"\s+", " ", s).strip()


def audit(records):
    issues = []          # (severity, message)
    ids = [r["id"] for r in records]
    keys = [norm(r["key"]) for r in records]
    if len(set(ids)) != len(ids):
        issues.append(("error", "Дубликаты id карточек"))
    if len(set(keys)) != len(keys):
        dups = [k for k, c in Counter(keys).items() if c > 1]
        issues.append(("error", f"Дубликаты ключевых фраз: {dups}"))

    for r in records:
        rid = r.get("id", "?")
        if not str(r.get("key", "")).strip():
            issues.append(("error", f"{rid}: пустая ключевая фраза"))
        if not str(r.get("question", "")).strip():
            issues.append(("error", f"{rid}: пустой вопрос"))
        if r.get("topic") not in ("pe", "obzh"):
            issues.append(("error", f"{rid}: неизвестная тема {r.get('topic')!r}"))
        t = r.get("type")
        if t == "single":
            if not str(r.get("answer", "")).strip():
                issues.append(("error", f"{rid}: single без ответа"))
        elif t == "gap":
            if "___" not in r.get("question", ""):
                issues.append(("error", f"{rid}: gap без пропуска ___"))
            if not str(r.get("answer", "")).strip():
                issues.append(("error", f"{rid}: gap без ответа"))
        elif t == "multi":
            opts = r.get("options") or []
            ok = [o for o in opts if o.get("ok")]
            if len(opts) < 3:
                issues.append(("error", f"{rid}: multi с <3 вариантами"))
            if len(ok) < 2:
                issues.append(("error", f"{rid}: multi с <2 верными вариантами"))
        elif t == "table":
            pairs = r.get("pairs") or []
            if len(pairs) < 3:
                issues.append(("error", f"{rid}: table с <3 парами"))
            if any(not p.get("l") or not p.get("r") for p in pairs):
                issues.append(("error", f"{rid}: table с неполной парой"))
        else:
            issues.append(("error", f"{rid}: неизвестный тип {t!r}"))
        img = r.get("img") or {}
        if img.get("kind") != "ill" or not img.get("name"):
            issues.append(("warn", f"{rid}: отсутствует векторная иллюстрация"))
        if not str(r.get("tags", "")).strip():
            issues.append(("warn", f"{rid}: нет синонимов для поиска (хуже покрытие запросов)"))

    # Покрытие типовыми учебными запросами (эмуляция индекса приложения)
    coverage = {}
    for q in TOPICAL_QUERIES:
        nq = norm(q)
        hits = [r for r in records if nq in norm(r["key"]) or nq in norm(r.get("tags", ""))]
        coverage[q] = len(hits)
    zero = [q for q, c in coverage.items() if c == 0]
    for q in zero:
        issues.append(("warn", f"Учебный запрос «{q}» не находит ни одной карточки"))

    dist_topic = Counter(r["topic"] for r in records)
    dist_type = Counter(r["type"] for r in records)
    recs_advice = []
    if dist_topic.get("pe", 0) and dist_topic.get("obzh", 0):
        ratio = min(dist_topic.values()) / max(dist_topic.values())
        if ratio < 0.6:
            recs_advice.append(
                f"Баланс тем нарушен: физкультура {dist_topic['pe']} vs ОБЖ {dist_topic['obzh']}; "
                "добавьте карточек в отстающую тему"
            )
    for t in ("single", "multi", "gap", "table"):
        if dist_type.get(t, 0) == 0:
            recs_advice.append(f"В банке нет заданий типа «{t}»")

    errors = [m for sev, m in issues if sev == "error"]
    warns = [m for sev, m in issues if sev == "warn"]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": str(SITE.relative_to(ROOT)),
        "cards_total": len(records),
        "topics": dict(dist_topic),
        "types": dict(dist_type),
        "query_coverage": coverage,
        "coverage_pct": round(100 * sum(1 for c in coverage.values() if c > 0) / len(coverage), 1),
        "errors": errors,
        "warnings": warns,
        "recommendations": recs_advice,
    }


def write_markdown(rep, out_dir):
    lines = [
        "# Аудит учебного банка «Ключ-Кадр»",
        "",
        f"- Сформирован CI: **{rep['generated_at']}**",
        f"- Источник данных: `{rep['source']}` (функция `makeSeeds()` — тот же код, что в браузере)",
        f"- Карточек в банке: **{rep['cards_total']}** (темы: {rep['topics']}; типы: {rep['types']})",
        f"- Покрытие типовых учебных запросов: **{rep['coverage_pct']}%**",
        f"- Критических ошибок данных: **{len(rep['errors'])}**, предупреждений: **{len(rep['warnings'])}**",
        "",
        "## Покрытие поисковых запросов",
        "",
        "| Запрос | Найдено карточек |",
        "|---|---|",
    ]
    for q, c in rep["query_coverage"].items():
        mark = "✅" if c else "⚠️"
        lines.append(f"| {mark} {q} | {c} |")
    lines += ["", "## Ошибки данных", ""]
    lines += [f"- ❌ {e}" for e in rep["errors"]] or ["- ошибок не обнаружено"]
    lines += ["", "## Предупреждения", ""]
    lines += [f"- ⚠️ {w}" for w in rep["warnings"]] or ["- предупреждений не обнаружено"]
    lines += ["", "## Рекомендации по развитию банка", ""]
    lines += [f"- 💡 {r}" for r in rep["recommendations"]] or ["- существенных замечаний к балансу нет"]
    lines.append("")
    (out_dir / "BANK_AUDIT.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "report"))
    args = ap.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    print("[audit] Извлекаю банк карточек из реального исходника страницы…")
    records = load_records()
    print(f"[audit] Карточек: {len(records)}")

    rep = audit(records)

    (out_dir / "audit.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(out_dir / "cards.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "key", "topic", "type", "question", "tags", "has_answer"])
        for r in records:
            w.writerow([r["id"], r["key"], r["topic"], r["type"], r["question"],
                        r.get("tags", ""), bool(r.get("answer"))])
    write_markdown(rep, out_dir)

    print(f"[audit] Отчёты: {out_dir}/audit.json, {out_dir}/BANK_AUDIT.md, {out_dir}/cards.csv")
    print(f"[audit] Покрытие учебных запросов: {rep['coverage_pct']}%")
    for w in rep["warnings"]:
        print("[audit][WARN]", w)
    for e in rep["errors"]:
        print("[audit][ERROR]", e)
    for r in rep["recommendations"]:
        print("[audit][ADVICE]", r)
    if rep["errors"]:
        print("[audit] СТАТУС: FAIL (критические ошибки данных)")
        return 1
    print("[audit] СТАТУС: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
