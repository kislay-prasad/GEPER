"""Standard 6-column PED (pedigree) parsing and validation for one family.

Columns (whitespace separated, PLINK/linkage convention): family ID, individual ID, paternal ID, maternal ID, sex
(1 = male, 2 = female, 0 = unknown), phenotype (-9 or 0 = missing, 1 = unaffected, 2 = affected). ``0`` as a parent ID means
"not in this pedigree". Lines that are blank or start with ``#`` are ignored.

Everything that is not a well-formed single-family pedigree is refused (``PedRefusal``), nothing is repaired:
  * a line with other than 6 columns, a sex or phenotype code outside the codes above, a duplicate individual;
  * more than one family ID;
  * a parent ID that has no row of its own ("parents present");
  * a father whose sex is coded female, a mother whose sex is coded male, one person named as both parents, a person who is
    their own parent, and any ancestry cycle.
A parent whose sex is 0 (unknown) is accepted; analyses that need it (X chromosome) treat it as unknown.

Note: geper/engines/sample_qc/ped.py is a separate, minimal parser written in parallel; the two are to be de-duplicated.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

SEX_MALE = "male"
SEX_FEMALE = "female"
SEX_UNKNOWN = "unknown"
_SEX_CODES = {"1": SEX_MALE, "2": SEX_FEMALE, "0": SEX_UNKNOWN}
_PHENOTYPE_CODES = {"-9": "missing", "0": "missing", "1": "unaffected", "2": "affected"}


class PedRefusal(ValueError):
    """The PED file is not a valid single-family pedigree. ``reasons`` are machine codes."""

    def __init__(self, reasons: Sequence[str]) -> None:
        self.reasons = list(reasons)
        super().__init__("PED refused: " + ", ".join(self.reasons))


@dataclass(frozen=True)
class PedIndividual:
    family_id: str
    individual_id: str
    father_id: Optional[str]
    mother_id: Optional[str]
    sex: str
    phenotype: str


@dataclass(frozen=True)
class Pedigree:
    family_id: str
    individuals: Dict[str, PedIndividual]

    def parents_of(self, individual_id: str) -> tuple[Optional[str], Optional[str]]:
        ind = self.individuals[individual_id]
        return ind.father_id, ind.mother_id

    def to_dict(self) -> Dict[str, object]:
        return {
            "family_id": self.family_id,
            "individuals": [
                {
                    "individual_id": i.individual_id,
                    "father_id": i.father_id,
                    "mother_id": i.mother_id,
                    "sex": i.sex,
                    "phenotype": i.phenotype,
                }
                for i in self.individuals.values()
            ],
        }


def parse_ped_lines(lines: Sequence[str]) -> Pedigree:
    reasons: List[str] = []
    individuals: Dict[str, PedIndividual] = {}
    families: List[str] = []
    for line_no, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cols = line.split()
        if len(cols) != 6:
            reasons.append(f"ped_line_malformed:line{line_no}:{len(cols)}_columns")
            continue
        fid, iid, pat, mat, sex, phen = cols
        if sex not in _SEX_CODES:
            reasons.append(f"ped_sex_invalid:line{line_no}:{sex}")
            continue
        if phen not in _PHENOTYPE_CODES:
            reasons.append(f"ped_phenotype_invalid:line{line_no}:{phen}")
            continue
        if iid == "0":
            reasons.append(f"ped_individual_id_invalid:line{line_no}")
            continue
        if iid in individuals:
            reasons.append(f"ped_duplicate_individual:{iid}")
            continue
        if fid not in families:
            families.append(fid)
        individuals[iid] = PedIndividual(
            family_id=fid,
            individual_id=iid,
            father_id=None if pat == "0" else pat,
            mother_id=None if mat == "0" else mat,
            sex=_SEX_CODES[sex],
            phenotype=_PHENOTYPE_CODES[phen],
        )
    if reasons:
        raise PedRefusal(reasons)
    if not individuals:
        raise PedRefusal(["ped_empty"])
    if len(families) > 1:
        raise PedRefusal(["ped_multiple_families:" + ",".join(families)])

    for ind in individuals.values():
        if ind.father_id is not None and ind.father_id == ind.mother_id:
            reasons.append(f"ped_same_individual_both_parents:{ind.individual_id}")
        for role, pid, wrong_sex in (("father", ind.father_id, SEX_FEMALE), ("mother", ind.mother_id, SEX_MALE)):
            if pid is None:
                continue
            if pid == ind.individual_id:
                reasons.append(f"ped_individual_is_own_parent:{pid}")
                continue
            parent = individuals.get(pid)
            if parent is None:
                reasons.append(f"ped_parent_not_listed:{role}:{pid}")
            elif parent.sex == wrong_sex:
                reasons.append(f"ped_{role}_sex_contradiction:{pid}:{parent.sex}")
    if reasons:
        raise PedRefusal(sorted(set(reasons)))
    cycle = _find_cycle(individuals)
    if cycle:
        raise PedRefusal([f"ped_ancestry_cycle:{'>'.join(cycle)}"])
    return Pedigree(family_id=families[0], individuals=individuals)


def _find_cycle(individuals: Dict[str, PedIndividual]) -> Optional[List[str]]:
    """An ancestry cycle (child -> parent -> ... -> child) as a path, or None. Iterative DFS with colouring."""
    state: Dict[str, int] = {}  # 1 = on stack, 2 = done
    for root in individuals:
        if state.get(root):
            continue
        stack: List[tuple[str, int]] = [(root, 0)]
        path: List[str] = []
        while stack:
            node, idx = stack.pop()
            if idx == 0:
                state[node] = 1
                path.append(node)
            ind = individuals[node]
            parents = [p for p in (ind.father_id, ind.mother_id) if p is not None and p in individuals]
            if idx < len(parents):
                stack.append((node, idx + 1))
                nxt = parents[idx]
                if state.get(nxt) == 1:
                    return path[path.index(nxt) :] + [nxt]
                if not state.get(nxt):
                    stack.append((nxt, 0))
            else:
                state[node] = 2
                path.pop()
    return None


def parse_ped(path: str) -> Pedigree:
    with open(path, "r", encoding="utf-8") as fh:
        return parse_ped_lines(fh.read().splitlines())
