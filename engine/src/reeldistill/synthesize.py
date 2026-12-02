"""Stage 4 — synthesize: all cards → one de-duplicated, fact-checked knowledge base (synth/kb.json).

taxonomy → assignment → per-section consolidation (map-reduce) → cross-section check → independent voices
→ fact-check → scoring → overview
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
from typing import Any

import numpy as np

from . import control
from .config import Config
from .prompts import (assign_prompt, consolidate_prompt, crosscheck_prompt, overview_prompt, taxonomy_prompt,
                      verify_prompt)
from .providers import Provider, ProviderError, StopRun, make_provider
from .scoring import creator_stats, norm_status, score_all
from .similarity import UnionFind, clusters, cosine_matrix, pack, tokens
from .store import Workspace, chunks, fingerprint, read_json, write_json
from .understand import norm_kind

log = logging.getLogger("reeldistill")

KB_SCHEMA = 1
STRONG_PROMO_CUES = {"sponsored", "affiliate", "discount code", "sells course/product", "comment-to-get funnel",
                     "lead magnet", "DM funnel"}


class SynthError(RuntimeError):
    pass


def _step(step: str, index: int, total: int, label: str) -> None:
    control.check_stop()
    control.emit("synth_step", step=step, index=index, total=total, label=label)


def slug(text: str, fallback: str = "section") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:48] or fallback


def _s(v: Any, limit: int = 1200) -> str:
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        v = "; ".join(str(x) for x in v if x)
    return str(v).strip()[:limit]


def _clean_id(v: Any) -> str:
    return str(v or "").strip().strip("[]()<>\"'` ").strip()


def _join_unique(values: list[str], sep: str = "; ") -> str:
    out: list[str] = []
    for v in values:
        v = (v or "").strip()
        if v and v.lower() not in {o.lower() for o in out}:
            out.append(v)
    return sep.join(out)


def _uid(claim_ids: list[str]) -> str:
    return "m" + hashlib.sha1("|".join(sorted(claim_ids)).encode()).hexdigest()[:8]


def _claim_index(claim_id: str) -> int:
    tail = claim_id.rsplit("#", 1)[-1]
    return int(tail) if tail.isdigit() else 0


class Synthesizer:
    def __init__(self, ws: Workspace, cfg: Config, provider: Provider | None = None):
        self.ws, self.cfg = ws, cfg
        self.s = cfg.synthesize
        self.lang = cfg.collection.output_language
        self.provider = provider or make_provider(cfg, ws, "synth")
        self.today = dt.date.today().isoformat()

    # ------------------------------------------------------------------
    def run(self, force_taxonomy: bool = False) -> dict:
        ws = self.ws
        items = ws.items()
        cards = {it["id"]: ws.load(it["id"], "card.json") for it in items}
        cards = {k: v for k, v in cards.items() if v}
        if not cards:
            raise SynthError("No reels have been understood yet: run `reeldistill understand` first.")
        extractions = {it["id"]: ws.load(it["id"], "extraction.json") or {} for it in items if it["id"] in cards}
        self.items = [it for it in items if it["id"] in cards]
        self.item_by_id = {it["id"]: it for it in self.items}
        self.item_order = {it["id"]: n for n, it in enumerate(self.items)}
        self.cards = cards

        claims = self.collect(cards)
        if not claims:
            raise SynthError("The understood reels contain no technical claims.")
        self.claims_by_id = {c["id"]: c for c in claims}
        write_json(ws.synth_dir / "claims.json", claims)
        log.info("Synthesizing %d claims from %d reels…", len(claims), len(cards))
        control.emit("synth_start", claims=len(claims), items=len(cards))

        sections = self.taxonomy(claims, force_taxonomy)
        assignment = self.assign(claims, sections)

        points: dict[str, dict] = {}
        contradictions: list[tuple[str, str, str]] = []
        section_summaries: dict[str, str] = {}
        for n_sec, sec in enumerate(sections, 1):
            sec_claims = [c for c in claims if assignment.get(c["id"]) == sec["id"]]
            if not sec_claims:
                continue
            _step("consolidate", n_sec, len(sections), f"Merging duplicates: {sec['title']}")
            units, contr, summary = self.consolidate_section(sec, sec_claims)
            section_summaries[sec["id"]] = summary
            contradictions.extend(contr)
            for u in units:
                p = self.make_point(u, sec["id"])
                points[p["id"]] = p
            log.info("  %s: %d claims → %d points", sec["title"], len(sec_claims), len(units))

        self.link_contradictions(points, contradictions)
        self.crosscheck(points, sections)
        scoring = self.voices_and_bias(extractions)
        self.verify(points)
        score_all(points, scoring)
        write_json(ws.synth_dir / "points.json", points)

        item_rows = self.item_rows(extractions, scoring)
        creators = creator_stats(points, item_rows, scoring)
        overview = self.overview(points, sections, item_rows)

        n_raw = len(claims)
        kb = {
            "schema": KB_SCHEMA,
            "collection": self.cfg.collection.name or self._collection_name(),
            "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "model": f"{self.provider.name}/{self.provider.model}",
            "output_language": self.lang,
            "stats": {
                "items": len(items),
                "items_understood": len(cards),
                "items_with_knowledge": sum(1 for c in cards.values() if c.get("claims")),
                "authors": len({it.get("author") for it in self.items if it.get("author")}),
                "raw_claims": n_raw,
                "points": len(points),
                "merged_duplicates": n_raw - len(points),
                "voices": len(set(scoring["voice_of"].values())),
                "reposts": len(scoring["reposts"]),
                "ai_calls": self.provider.calls,
                "ai_cache_hits": self.provider.cache_hits,
            },
            "overview": overview,
            "sections": [dict(sec, summary=section_summaries.get(sec["id"], ""),
                              points=[pid for pid, p in points.items() if p["section"] == sec["id"]])
                         for sec in sections if any(p["section"] == sec["id"] for p in points.values())],
            "points": points,
            "contradictions": self._contradiction_list(points),
            "items": item_rows,
            "creators": creators,
            "reposts": scoring["reposts"],
            "_scoring": scoring,
        }
        write_json(ws.synth_dir / "kb.json", kb)
        return kb

    # ------------------------------------------------------------------
    def _collection_name(self) -> str:
        names = [it.get("collection") for it in self.items if it.get("collection")]
        return max(set(names), key=names.count) if names else "Saved reels"

    def collect(self, cards: dict[str, dict]) -> list[dict]:
        claims = []
        for it in self.items:
            card = cards.get(it["id"])
            if not card:
                continue
            for c in card.get("claims", []):
                claims.append({**c, "item": it["id"], "author": it.get("author") or "", "topics": card.get("topics", [])})
        return claims

    # -- taxonomy --------------------------------------------------------
    def taxonomy(self, claims: list[dict], force: bool) -> list[dict]:
        path = self.ws.synth_dir / "taxonomy.json"
        old = read_json(path)
        knowledge_items = [i for i, c in self.cards.items() if c.get("claims")]
        if old and not force:
            known = set(old.get("items", []))
            new = [i for i in knowledge_items if i not in known]
            if known and len(new) <= 0.25 * len(known):
                if new:
                    log.info("Reusing the table of contents (%d new reels fit into it; use --retaxonomy to rebuild).", len(new))
                return old["sections"]
        n_claims = len(claims)
        min_s = max(1, min(self.s.min_sections, n_claims // 6 or 1))
        max_s = max(min_s, min(self.s.max_sections, max(2, n_claims // 3)))
        lines = []
        rows = [(i, self.cards[i]) for i in knowledge_items]
        if len(rows) > 600:  # keep the prompt bounded on huge collections
            step = len(rows) / 600
            rows = [rows[int(k * step)] for k in range(600)]
        for _i, card in rows:
            lines.append(f"- {card.get('summary') or card['claims'][0]['statement']} [{', '.join(card.get('topics', []))}]")
        _step("taxonomy", 1, 1, "Building the table of contents")
        system, prompt = taxonomy_prompt(lines, self.cfg.collection.name or self._collection_name(), min_s, max_s, self.lang)
        sections: list[dict] = []
        try:
            raw, _ = self.provider.generate_json(task="taxonomy", system=system, prompt=prompt,
                                                 payload={"claims": claims, "cards": self.cards, "max": max_s})
            rows_out = raw.get("sections") if isinstance(raw, dict) else raw
            for s in rows_out or []:
                if not isinstance(s, dict):
                    continue
                title = _s(s.get("title") or s.get("name"), 80)
                if not title:
                    continue
                sid = slug(_s(s.get("id")) or title)
                while any(x["id"] == sid for x in sections):
                    sid += "-2"
                sections.append({"id": sid, "title": title, "description": _s(s.get("description"), 300)})
        except StopRun:
            raise
        except ProviderError as exc:
            log.warning("Taxonomy failed (%s); using a single section.", exc)
        if not any(s["id"] == "misc" for s in sections):
            sections.append({"id": "misc", "title": "Other", "description": "Points that don't fit any other section."})
        write_json(path, {"sections": sections, "items": knowledge_items, "_fp": fingerprint(sections)})
        return sections

    # -- assignment ------------------------------------------------------
    def assign(self, claims: list[dict], sections: list[dict]) -> dict[str, str]:
        path = self.ws.synth_dir / "assignments.json"
        sec_fp = fingerprint([s["id"] for s in sections])
        old = read_json(path) or {}
        mapping: dict[str, str] = dict(old.get("map", {})) if old.get("_sections_fp") == sec_fp else {}
        valid = {s["id"] for s in sections}
        mapping = {k: v for k, v in mapping.items() if v in valid and k in self.claims_by_id}
        todo = [c for c in claims if c["id"] not in mapping]
        if len(valid) == 1:
            for c in todo:
                mapping[c["id"]] = "misc"
            todo = []
        sec_lines = [f"- {s['id']}: {s['title']} — {s['description']}" for s in sections]
        n_batches = -(-len(todo) // max(1, int(self.s.assign_batch)))
        for n_batch, batch in enumerate(chunks(todo, self.s.assign_batch), 1):
            _step("assign", n_batch, n_batches, "Sorting claims into sections")
            lines = [f"{c['id']} | {c['kind']} | {c['statement']} | {', '.join(c.get('topics', []))}" for c in batch]
            system, prompt = assign_prompt(sec_lines, lines)
            try:
                raw, _ = self.provider.generate_json(task="assign", system=system, prompt=prompt,
                                                     payload={"claims": batch, "sections": sections})
            except StopRun:
                raise
            except ProviderError as exc:
                log.warning("Assignment batch failed (%s); those claims go to 'misc'.", exc)
                raw = {}
            got = raw.get("assignments", raw) if isinstance(raw, dict) else {}
            if isinstance(got, list):  # [{"id":..,"section":..}]
                got = {_clean_id(r.get("id") or r.get("claim")): r.get("section") or r.get("section_id")
                       for r in got if isinstance(r, dict)}
            got = {_clean_id(k): slug(_s(v), "misc") for k, v in (got or {}).items()}
            for c in batch:
                sec = got.get(c["id"])
                mapping[c["id"]] = sec if sec in valid else "misc"
            write_json(path, {"map": mapping, "_sections_fp": sec_fp})
        write_json(path, {"map": mapping, "_sections_fp": sec_fp})
        return mapping

    # -- consolidation ---------------------------------------------------
    def _unit_from_claim(self, c: dict) -> dict:
        return {"id": c["id"], "kind": c["kind"], "statement": c["statement"], "conditions": c.get("conditions", ""),
                "rationale": c.get("rationale", ""), "nuance": "", "claims": [c["id"]],
                "authors": [c.get("author") or "?"]}

    @staticmethod
    def _unit_line(u: dict) -> str:
        authors = sorted({a for a in u["authors"] if a})
        src = ", ".join("@" + a for a in authors[:4]) + ("…" if len(authors) > 4 else "")
        if len(u["claims"]) > 1:
            src += f" ({len(u['claims'])} claims)"
        return (f"[{u['id']}] {u['kind']} | {u['statement']} | conditions: {u['conditions'] or '-'} | "
                f"why: {u['rationale'] or '-'} | {src}")

    def _consolidate_call(self, sec: dict, units: list[dict], merged: bool) -> tuple[list[dict], list, str]:
        if len(units) == 1:
            return units, [], ""
        lines = [self._unit_line(u) for u in units]
        system, prompt = consolidate_prompt(sec["title"], sec.get("description", ""), lines, self.lang, merged)
        try:
            raw, _ = self.provider.generate_json(task="consolidate", system=system, prompt=prompt,
                                                 payload={"units": units, "section": sec})
        except StopRun:
            raise
        except ProviderError as exc:
            log.warning("Consolidation failed for %s (%s); keeping its claims unmerged.", sec["title"], exc)
            return units, [], ""
        if isinstance(raw, list):
            raw = {"groups": raw}
        if not isinstance(raw, dict):
            raw = {}
        by_id = {u["id"]: u for u in units}
        seen: set[str] = set()
        out: list[dict] = []
        key_to_unit: dict[str, dict] = {}
        member_to_unit: dict[str, dict] = {}
        for n, g in enumerate(raw.get("groups") or []):
            if not isinstance(g, dict):
                continue
            mids = [_clean_id(m) for m in (g.get("member_ids") or g.get("members") or g.get("ids") or [])]
            mids = [m for m in dict.fromkeys(mids) if m in by_id and m not in seen]
            if not mids:
                continue
            seen.update(mids)
            members = [by_id[m] for m in mids]
            claim_ids = [cid for m in members for cid in m["claims"]]
            if len(members) == 1:
                nu = dict(members[0])
                for field in ("conditions", "rationale", "nuance"):
                    nu[field] = _s(g.get(field)) or nu[field]
            else:
                longest = max(members, key=lambda u: len(u["statement"]))
                nu = {
                    "id": _uid(claim_ids),
                    "kind": norm_kind(g.get("kind") or longest["kind"]),
                    "statement": _s(g.get("canonical") or g.get("statement"), 600) or longest["statement"],
                    "conditions": _s(g.get("conditions")) or _join_unique([m["conditions"] for m in members]),
                    "rationale": _s(g.get("rationale")) or _join_unique([m["rationale"] for m in members]),
                    "nuance": _s(g.get("nuance")) or _join_unique([m["nuance"] for m in members]),
                    "claims": claim_ids,
                    "authors": sorted({a for m in members for a in m["authors"]}),
                }
            out.append(nu)
            key_to_unit[_clean_id(g.get("key")) or f"g{n + 1}"] = nu
            for m in mids:
                member_to_unit[m] = nu
        for u in units:  # anything the model forgot stays as its own point
            if u["id"] not in seen:
                out.append(u)
                member_to_unit[u["id"]] = u

        def resolve(ref: Any) -> dict | None:
            r = _clean_id(ref)
            return key_to_unit.get(r) or member_to_unit.get(r)

        contradictions = []
        for c in raw.get("contradictions") or []:
            if not isinstance(c, dict):
                continue
            a, b = resolve(c.get("a")), resolve(c.get("b"))
            if a is not None and b is not None and a is not b:
                contradictions.append((a["claims"][0], b["claims"][0], _s(c.get("explanation"), 400)))
        return out, contradictions, _s(raw.get("summary"), 800)

    def consolidate_section(self, sec: dict, sec_claims: list[dict]) -> tuple[list[dict], list, str]:
        sec_claims = sorted(sec_claims, key=lambda c: (self.item_order.get(c["item"], 0), c["id"]))
        units = [self._unit_from_claim(c) for c in sec_claims]
        if len(units) == 1:
            return units, [], ""
        batch = max(10, int(self.s.consolidate_batch))
        contradictions: list = []
        level = 0
        while len(units) > batch:
            level += 1
            groups = clusters([u["statement"] + " " + u["conditions"] for u in units], threshold=0.3)
            new_units: list[dict] = []
            for ch in pack(groups, batch):
                got, contr, _ = self._consolidate_call(sec, [units[i] for i in ch], merged=level > 1)
                new_units.extend(got)
                contradictions.extend(contr)
            if len(new_units) >= len(units):
                break  # the model merged nothing more; stop
            units = new_units
        if len(units) <= int(batch * 1.5):
            final, contr, summary = self._consolidate_call(sec, units, merged=level > 0)
            contradictions.extend(contr)
            return final, contradictions, summary
        return units, contradictions, ""

    def make_point(self, unit: dict, section_id: str) -> dict:
        claims = [self.claims_by_id[cid] for cid in unit["claims"] if cid in self.claims_by_id]
        claims.sort(key=lambda c: (self.item_order.get(c["item"], 0), _claim_index(c["id"])))
        anchor = claims[0]["id"] if claims else unit["id"]
        pid = "p-" + hashlib.sha1(anchor.encode()).hexdigest()[:8]
        items = list(dict.fromkeys(c["item"] for c in claims))
        evidence = []
        for c in claims:
            it = self.item_by_id.get(c["item"], {})
            for e in c.get("evidence") or [{"modality": "caption"}]:
                evidence.append({"item": c["item"], "claim": c["id"], "author": it.get("author", ""),
                                 "url": it.get("url", ""), **{k: e.get(k) for k in ("modality", "t", "slide", "quote")}})
        codes, seen_code = [], set()
        for c in claims:
            code = (c.get("code") or "").strip()
            key = re.sub(r"\s+", "", code)
            if code and key not in seen_code:
                seen_code.add(key)
                codes.append({"code": code, "item": c["item"]})
        return {
            "id": pid,
            "section": section_id,
            "kind": norm_kind(unit["kind"]),
            "statement": unit["statement"],
            "conditions": unit.get("conditions", ""),
            "rationale": unit.get("rationale", ""),
            "nuance": unit.get("nuance", ""),
            "members": [c["id"] for c in claims],
            "items": items,
            "authors": list(dict.fromkeys(self.item_by_id.get(i, {}).get("author", "") for i in items)),
            "evidence": evidence,
            "code": codes,
            "phrasings": [{"claim": c["id"], "statement": c["statement"]} for c in claims] if len(claims) > 1 else [],
            "contradicts": [],
            "verification": {},
        }

    # -- contradictions & cross-section duplicates -------------------------------
    @staticmethod
    def _point_of_claim(points: dict[str, dict]) -> dict[str, str]:
        return {cid: pid for pid, p in points.items() for cid in p["members"]}

    def link_contradictions(self, points: dict[str, dict], contradictions: list[tuple[str, str, str]]) -> None:
        owner = self._point_of_claim(points)
        for a_claim, b_claim, expl in contradictions:
            a, b = owner.get(a_claim), owner.get(b_claim)
            if a and b and a != b:
                self._add_conflict(points, a, b, expl)

    @staticmethod
    def _add_conflict(points: dict[str, dict], a: str, b: str, expl: str) -> None:
        for x, y in ((a, b), (b, a)):
            if not any(c["point"] == y for c in points[x]["contradicts"]):
                points[x]["contradicts"].append({"point": y, "explanation": expl})

    def _contradiction_list(self, points: dict[str, dict]) -> list[dict]:
        out, seen = [], set()
        for pid, p in points.items():
            for c in p.get("contradicts", []):
                key = tuple(sorted((pid, c["point"])))
                if key in seen or c["point"] not in points:
                    continue
                seen.add(key)
                out.append({"a": key[0], "b": key[1], "explanation": c.get("explanation", "")})
        return out

    def crosscheck(self, points: dict[str, dict], sections: list[dict]) -> None:
        ids = list(points)
        if len(ids) < 2:
            return
        sim = cosine_matrix([points[i]["statement"] + " " + points[i]["conditions"] for i in ids])
        sec = np.array([points[i]["section"] for i in ids])
        mask = np.triu((sim >= self.s.crosscheck_threshold) & (sec[:, None] != sec[None, :]), k=1)
        cands = [(float(sim[a, b]), ids[a], ids[b]) for a, b in np.argwhere(mask)]
        cands.sort(reverse=True)
        cands = cands[: self.s.crosscheck_max_pairs]
        if not cands:
            return
        titles = {s["id"]: s["title"] for s in sections}
        uf_ids = {pid: n for n, pid in enumerate(ids)}
        uf = UnionFind(len(ids))
        n_batches = -(-len(cands) // 40)
        for n_batch, batch in enumerate(chunks(cands, 40), 1):
            _step("crosscheck", n_batch, n_batches, "Looking for duplicates across sections")
            lines, keymap = [], {}
            for n, (_, a, b) in enumerate(batch, 1):
                key = f"p{n}"
                keymap[key] = (a, b)
                pa, pb = points[a], points[b]
                lines.append(f"{key}: A [{titles.get(pa['section'], pa['section'])}] ({pa['kind']}) {pa['statement']} "
                             f"|| B [{titles.get(pb['section'], pb['section'])}] ({pb['kind']}) {pb['statement']}")
            system, prompt = crosscheck_prompt(lines)
            try:
                raw, _ = self.provider.generate_json(task="crosscheck", system=system, prompt=prompt,
                                                     payload={"pairs": [(points[a], points[b]) for _, a, b in batch]})
            except StopRun:
                raise
            except ProviderError as exc:
                log.warning("Cross-section check failed (%s); skipping the remaining pairs.", exc)
                break
            rows = raw.get("pairs", []) if isinstance(raw, dict) else raw
            for r in rows or []:
                if not isinstance(r, dict):
                    continue
                pair = keymap.get(_clean_id(r.get("pair")))
                if not pair:
                    continue
                rel = _s(r.get("relation")).lower()
                a, b = pair
                if rel == "same":
                    uf.union(uf_ids[a], uf_ids[b])
                elif rel.startswith("contradict"):
                    self._add_conflict(points, a, b, _s(r.get("explanation"), 400))
        # Merge each "same" group into its best-supported point.
        for group in uf.groups():
            if len(group) < 2:
                continue
            pids = [ids[g] for g in group]
            pids.sort(key=lambda p: (-len(points[p]["members"]), p))
            keep = points[pids[0]]
            for other_id in pids[1:]:
                other = points.pop(other_id)
                keep["members"] += other["members"]
                keep["items"] = list(dict.fromkeys(keep["items"] + other["items"]))
                keep["authors"] = list(dict.fromkeys(keep["authors"] + other["authors"]))
                keep["evidence"] += other["evidence"]
                known = {re.sub(r"\s+", "", c["code"]) for c in keep["code"]}
                keep["code"] += [c for c in other["code"] if re.sub(r"\s+", "", c["code"]) not in known]
                keep["phrasings"] = (keep["phrasings"] or [{"claim": m, "statement": keep["statement"]} for m in keep["members"][:1]])
                keep["phrasings"] += other["phrasings"] or [{"claim": other["members"][0], "statement": other["statement"]}]
                keep["conditions"] = _join_unique([keep["conditions"], other["conditions"]])
                keep["nuance"] = _join_unique([keep["nuance"], other["nuance"]])
                for c in other["contradicts"]:
                    if c["point"] in points and c["point"] != keep["id"]:
                        self._add_conflict(points, keep["id"], c["point"], c.get("explanation", ""))
                for p in points.values():  # re-point references to the removed point
                    p["contradicts"] = [dict(c, point=keep["id"]) if c["point"] == other_id else c
                                        for c in p["contradicts"]]
        for p in points.values():  # no self-conflicts, no dangling or duplicate references
            clean, seen = [], set()
            for c in p["contradicts"]:
                if c["point"] == p["id"] or c["point"] not in points or c["point"] in seen:
                    continue
                seen.add(c["point"])
                clean.append(c)
            p["contradicts"] = clean
        log.info("Cross-section check: %d candidate pairs reviewed.", len(cands))

    # -- independence & bias inputs --------------------------------------------
    def voices_and_bias(self, extractions: dict[str, dict]) -> dict:
        ids = [it["id"] for it in self.items]
        texts, lengths = [], []
        for i in ids:
            ex = extractions.get(i) or {}
            transcript = " ".join(s["text"] for s in (ex.get("transcript") or {}).get("segments", []))
            ocr = " ".join(f.get("ocr", "") for f in (ex.get("visual") or {}).get("frames", []))
            caption = re.sub(r"#\w+", " ", self.item_by_id[i].get("caption", ""))
            card = self.cards.get(i) or {}
            claims = " ".join(c["statement"] for c in card.get("claims", []))
            text = f"{transcript} {ocr} {caption}"
            if len(tokens(text)) < 40:  # little raw text: compare what the reel teaches instead
                text = f"{text} {claims}"
            texts.append(text)
            lengths.append(len(tokens(text)))
        uf = UnionFind(len(ids))
        by_author: dict[str, int] = {}
        for n, i in enumerate(ids):
            it = self.item_by_id[i]
            for a in [it.get("author")] + list(it.get("coauthors") or []):
                if not a:
                    continue
                if a in by_author:
                    uf.union(by_author[a], n)
                else:
                    by_author[a] = n
        reposts: list[list[str]] = []
        if len(ids) > 1:
            sim = cosine_matrix(texts)
            rp = UnionFind(len(ids))
            for a in range(len(ids)):
                for b in range(a + 1, len(ids)):
                    if lengths[a] >= 25 and lengths[b] >= 25 and sim[a, b] >= self.s.repost_threshold:
                        uf.union(a, b)
                        rp.union(a, b)
            for g in rp.groups():
                if len(g) > 1:
                    group = [ids[x] for x in g]
                    if len({self.item_by_id[x].get("author") for x in group}) > 1:
                        reposts.append(group)
        voice_of = {ids[n]: f"v{uf.find(n)}" for n in range(len(ids))}
        promo_items, absolutist = [], []
        for i in ids:
            card = self.cards.get(i) or {}
            cues = set(((extractions.get(i) or {}).get("caption") or {}).get("promo_cues") or [])
            if (card.get("promo") or {}).get("is_promotional") or (cues & STRONG_PROMO_CUES):
                promo_items.append(i)
            absolutist += [c["id"] for c in card.get("claims", []) if c.get("absolutist")]
        return {"voice_of": voice_of, "promo_items": promo_items, "absolutist_claims": absolutist, "reposts": reposts}

    # -- fact-check ------------------------------------------------------------
    def _verify_key(self, p: dict, grounded: bool) -> str:
        return fingerprint("verify", self.provider.name, self.provider.model, grounded, p["kind"], p["statement"],
                           p["conditions"])

    def verify(self, points: dict[str, dict]) -> None:
        path = self.ws.synth_dir / "verdicts.json"
        cache: dict = read_json(path) or {}
        grounded = bool(self.s.grounded_verification) and self.provider.name == "gemini"
        if self.s.grounded_verification and not grounded:
            log.warning("grounded_verification needs provider = gemini; using model knowledge only.")
        todo = [p for p in points.values() if self._verify_key(p, grounded) not in cache]
        size = self.s.grounded_batch if grounded else self.s.verify_batch
        if todo:
            log.info("Fact-checking %d points (%d already checked)…", len(todo), len(points) - len(todo))
        n_batches = -(-len(todo) // max(1, int(size)))
        for n_batch, batch in enumerate(chunks(todo, size), 1):
            _step("verify", n_batch, n_batches, f"Fact-checking ({len(todo)} points)")
            lines = [f"{p['id']} | {p['kind']} | {p['statement']} | {p['conditions'] or '-'}" for p in batch]
            system, prompt = verify_prompt(lines, self.today, self.lang, grounded)
            try:
                raw, meta = self.provider.generate_json(task="verify", system=system, prompt=prompt,
                                                        tools="google_search" if grounded else None,
                                                        payload={"points": batch})
            except StopRun:
                write_json(path, cache)
                raise
            except ProviderError as exc:
                log.warning("Fact-check batch failed (%s); those points stay unverified.", exc)
                continue
            rows = raw.get("verdicts", raw) if isinstance(raw, dict) else raw
            got = {}
            for r in rows or []:
                if isinstance(r, dict):
                    got[_clean_id(r.get("id"))] = r
            for p in batch:
                r = got.get(p["id"])
                if not r:
                    continue  # retried on the next run
                try:
                    conf = round(min(1.0, max(0.0, float(r.get("confidence", 0.5)))), 2)
                except (TypeError, ValueError):
                    conf = 0.5
                refs = r.get("references") or []
                if isinstance(refs, str):
                    refs = [refs]
                verdict = {
                    "status": norm_status(r.get("status")),
                    "confidence": conf,
                    "rationale": _s(r.get("rationale"), 600),
                    "correction": _s(r.get("correction"), 600),
                    "references": [_s(x, 300) for x in refs if _s(x)][:5],
                    "method": "ai_web_grounded" if grounded else "ai_model_knowledge",
                    "model": f"{self.provider.name}/{self.provider.model}",
                    "checked_on": self.today,
                }
                if grounded and meta.get("sources"):
                    verdict["searched"] = meta["sources"][:8]
                cache[self._verify_key(p, grounded)] = verdict
            write_json(path, cache)
        for p in points.values():
            p["verification"] = dict(cache.get(self._verify_key(p, grounded)) or {
                "status": "unverified", "confidence": 0.0, "rationale": "Not fact-checked yet.", "correction": "",
                "references": [], "method": "none"})

    # -- reporting helpers ------------------------------------------------------
    def item_rows(self, extractions: dict[str, dict], scoring: dict) -> list[dict]:
        promo = set(scoring["promo_items"])
        rows = []
        for it in self.items:
            card = self.cards.get(it["id"]) or {}
            claims = card.get("claims", [])
            cues = ((extractions.get(it["id"]) or {}).get("caption") or {}).get("promo_cues") or []
            rows.append({
                "id": it["id"], "url": it.get("url", ""), "author": it.get("author", ""), "type": it.get("type", ""),
                "posted_at": it.get("posted_at", ""), "summary": card.get("summary", ""),
                "topics": card.get("topics", []), "claims": len(claims), "has_knowledge": bool(claims),
                "promo": it["id"] in promo,
                "promo_signals": list(dict.fromkeys((card.get("promo") or {}).get("signals", []) + cues)),
                "absolutist_claims": sum(1 for c in claims if c.get("absolutist")),
                "shows_evidence": bool((card.get("style") or {}).get("shows_evidence")),
                "clickbait": bool((card.get("style") or {}).get("clickbait_hook")),
            })
        return rows

    def overview(self, points: dict[str, dict], sections: list[dict], item_rows: list[dict]) -> dict:
        content = []
        for sec in sections:
            ps = [p for p in points.values() if p["section"] == sec["id"]]
            if not ps:
                continue
            ps.sort(key=lambda p: (-p["confidence"]["score"], -p["voices"]))
            content.append(f"## {sec['title']}")
            for p in ps[:12]:
                content.append(f"- {p['verification']['status']} | {p['confidence']['label']} | {p['voices']} | "
                               f"{p['statement']}")
        flagged = [p for p in points.values()
                   if p["verification"]["status"] in ("disputed", "outdated") or p.get("contradicts")]
        if flagged:
            content.append("## Flagged points")
            for p in flagged[:25]:
                corr = p["verification"].get("correction")
                content.append(f"- {p['verification']['status']} | {p['statement']}" + (f" → {corr}" if corr else ""))
        authors = {r["author"] for r in item_rows if r["author"]}
        _step("overview", 1, 1, "Writing the overview")
        system, prompt = overview_prompt(content, len(item_rows), len(authors),
                                         self.cfg.collection.name or self._collection_name(), self.lang)
        try:
            raw, _ = self.provider.generate_json(task="overview", system=system, prompt=prompt,
                                                 payload={"points": points})
        except StopRun:
            raise
        except ProviderError as exc:
            log.warning("Overview failed (%s).", exc)
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        return {
            "tldr": [_s(x, 400) for x in raw.get("tldr") or [] if _s(x)][:10],
            "themes": _s(raw.get("themes"), 1200),
            "cautions": [_s(x, 400) for x in raw.get("cautions") or [] if _s(x)][:5],
        }
