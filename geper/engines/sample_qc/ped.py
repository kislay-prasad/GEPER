"""Minimal PED (PLINK / LINKAGE pedigree) parser and expected kinship coefficients. Pure stdlib; strict.

Format: whitespace-separated, at least 6 columns per line: family_id, individual_id, father_id, mother_id, sex, phenotype
(extra columns are ignored). ``0`` means unknown parent. Sex: 1 = male, 2 = female, anything else = unknown. Lines starting
with ``#`` are comments.

Refused (``SampleQcRefusal``): fewer than 6 columns, an individual listed twice (individual IDs must be unique across the
file because they are matched to VCF sample names), a parent that is not itself listed in the same family, an individual
who is their own parent, a father recorded as female or a mother recorded as male, and pedigree loops (an individual who is
their own ancestor).

``expected_kinship(ped, a, b)`` is the kinship coefficient implied by the pedigree, with founders assumed unrelated and
non-inbred (standard recursion: phi(a,a) = (1 + phi(father, mother)) / 2; for a != b, with a not an ancestor of b,
phi(a,b) = (phi(father_a, b) + phi(mother_a, b)) / 2). Individuals in different families are unrelated (phi = 0).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .vcf import SampleQcRefusal

SEX_MALE = "male"
SEX_FEMALE = "female"
SEX_UNKNOWN = "unknown"


@dataclass(frozen=True)
class PedIndividual:
    family_id: str
    individual_id: str
    father_id: Optional[str]
    mother_id: Optional[str]
    sex: str
    phenotype: str


class Pedigree:
    def __init__(self, individuals: List[PedIndividual]) -> None:
        self.individuals: Dict[str, PedIndividual] = {i.individual_id: i for i in individuals}
        self._depth: Dict[str, int] = {}
        self._phi: Dict[Tuple[str, str], float] = {}
        for iid in self.individuals:
            self.depth(iid, ())

    def __contains__(self, iid: object) -> bool:
        return iid in self.individuals

    def parents(self, iid: str) -> Tuple[Optional[str], Optional[str]]:
        ind = self.individuals[iid]
        return ind.father_id, ind.mother_id

    def depth(self, iid: str, stack: Tuple[str, ...]) -> int:
        if iid in self._depth:
            return self._depth[iid]
        if iid in stack:
            raise SampleQcRefusal([f"ped_loop:{iid}"])
        parents = [p for p in self.parents(iid) if p is not None]
        d = 0 if not parents else 1 + max(self.depth(p, stack + (iid,)) for p in parents)
        self._depth[iid] = d
        return d

    def kinship(self, a: Optional[str], b: Optional[str]) -> float:
        if a is None or b is None:
            return 0.0
        key = (a, b) if a <= b else (b, a)
        cached = self._phi.get(key)
        if cached is not None:
            return cached
        if a == b:
            f, m = self.parents(a)
            value = 0.5 * (1.0 + self.kinship(f, m))
        else:
            if self.individuals[a].family_id != self.individuals[b].family_id:
                value = 0.0
            else:
                # Recurse on the individual further from the founders: it cannot be an ancestor of the other.
                x, y = (a, b) if self._depth[a] >= self._depth[b] else (b, a)
                f, m = self.parents(x)
                value = 0.5 * (self.kinship(f, y) + self.kinship(m, y)) if (f or m) else 0.0
        self._phi[key] = value
        return value


def parse_ped(text: str) -> Pedigree:
    rows: List[PedIndividual] = []
    seen: Dict[str, int] = {}
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cols = line.split()
        if len(cols) < 6:
            raise SampleQcRefusal([f"ped_malformed:line{line_no}:columns={len(cols)}<6"])
        fam, iid, fat, mot, sex, phen = cols[:6]
        if iid == "0":
            raise SampleQcRefusal([f"ped_individual_id_invalid:line{line_no}"])
        if iid in seen:
            raise SampleQcRefusal([f"ped_individual_listed_twice:{iid}:lines{seen[iid]},{line_no}"])
        seen[iid] = line_no
        father = None if fat == "0" else fat
        mother = None if mot == "0" else mot
        if iid in (father, mother):
            raise SampleQcRefusal([f"ped_individual_is_own_parent:{iid}"])
        sex_s = SEX_MALE if sex == "1" else SEX_FEMALE if sex == "2" else SEX_UNKNOWN
        rows.append(PedIndividual(fam, iid, father, mother, sex_s, phen))
    if not rows:
        raise SampleQcRefusal(["ped_empty"])
    by_id = {r.individual_id: r for r in rows}
    problems: List[str] = []
    for r in rows:
        for role, pid in (("father", r.father_id), ("mother", r.mother_id)):
            if pid is None:
                continue
            parent = by_id.get(pid)
            if parent is None or parent.family_id != r.family_id:
                problems.append(f"ped_{role}_not_listed_in_family:{r.individual_id}:{pid}")
            elif role == "father" and parent.sex == SEX_FEMALE:
                problems.append(f"ped_father_recorded_female:{pid}")
            elif role == "mother" and parent.sex == SEX_MALE:
                problems.append(f"ped_mother_recorded_male:{pid}")
    if problems:
        raise SampleQcRefusal(sorted(set(problems)))
    return Pedigree(rows)


def expected_kinship(ped: Pedigree, a: str, b: str) -> Optional[float]:
    """Pedigree kinship of two listed individuals; ``None`` when either is not in the PED."""
    if a not in ped or b not in ped:
        return None
    return ped.kinship(a, b)
