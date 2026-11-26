"""Bounded, source-linked evidence selection; not a new truth verifier.
No labels or external API. Original search ranking is immutable. A dependency
must be a literal reference or a numbered note in the same document/scope.
Model-specific query requirements are candidate coverage, not support claims.
"""
from __future__ import annotations
from dataclasses import dataclass
from itertools import combinations
import re
from src.retrieval.query_understanding import analyze, FEATURES
from src.retrieval.ranked_companion import (_norm, _terms, _relevant, _leaf, _markers,
    _notes, _same_scope, _redundant, _REFERENCE, _CONDITION)

@dataclass(frozen=True)
class Edge:
    root: str
    target: str
    kind: str
    model: str

@dataclass(frozen=True)
class Plan:
    chunks: tuple
    reason: str = 'unchanged'
    edges: tuple[Edge,...] = ()
    required: tuple[str,...] = ()
    covered: tuple[str,...] = ()
    added: tuple[str,...] = ()
    removed: tuple[str,...] = ()
    before_bytes: int = 0
    after_bytes: int = 0
    unresolved: tuple[str,...] = ()


def _source_ok(c):
    return (c.document_type == 'pdf' and c.pdf_page >= 1 and bool(c.section)
            and c.chunk_id.startswith(f'{c.document_id}#p{c.pdf_page}#'))


def _requirements(analysis):
    out = {}
    for req in analysis.requirements:
        if not req.model or not req.item:
            continue
        # Do not treat a feature inferred from the question as a support fact.
        # Retain condition variants as separate candidate slots.
        key = (req.model, req.item, req.conditions)
        out.setdefault(key, req)
    return tuple(out.values())


def _matches(req,c):
    if req.model not in c.applicable_models or not _source_ok(c):
        return False
    item = req.item.split('|')[0]
    if ':' in item:
        group, name = item.split(':',1)
        rx = FEATURES.get(group,{}).get(name)
        if rx is None or not rx.search(c.text): return False
        # A procedure that merely mentions a connection is not a positive
        # support statement, and is not selected as such.
        if 'support' in req.intents and c.chunk_type != 'table_row': return False
    elif _norm(item) not in _norm(c.text):
        return False
    if req.conditions:
        for condition in req.conditions:
            terms = _terms(condition)
            if terms and not terms <= _relevant(c.text,terms): return False
    if req.answer_type == 'value' and not re.search(r'\d',c.text): return False
    if req.answer_type == 'menu_path' and not (re.search(r'\[[^\]]+\]',c.text) or c.chunk_type=='procedure'):return False
    if req.answer_type == 'steps' and c.chunk_type not in ('procedure','text'): return False
    return True


def _links(root, model, pool, question, *, inherited=False):
    """Return all unambiguous dependencies, or no expansion if any is unresolved."""
    if not _source_ok(root) or model not in root.applicable_models: return (),()
    marks = _markers(root) if inherited or _CONDITION.search(question) else set()
    refs = {_norm(m.group(1).strip().rstrip('.。')) for m in _REFERENCE.finditer(root.text)}
    if len(marks)+len(refs)>4: return (),('link_limit',)
    same = [c for c in pool if c.chunk_id != root.chunk_id and _source_ok(c)
            and c.document_id==root.document_id and c.source_url==root.source_url
            and c.version==root.version and model in c.applicable_models]
    targets=[]; missing=[]
    for mark in sorted(marks):
        matches=[c for c in same if c.section==root.section and 0<=c.pdf_page-root.pdf_page<=3 and mark in _notes(c)]
        if len(matches)!=1: missing.append(f'{root.chunk_id}:note:{mark}');continue
        targets.append((matches[0],'numbered_note'))
    for ref in sorted(refs):
        matches=[c for c in same if _norm(_leaf(c.section))==ref]
        if len(matches)!=1: missing.append(f'{root.chunk_id}:reference:{ref}');continue
        targets.append((matches[0],'section_reference'))
    if missing: return (),tuple(missing)
    return tuple({(c.chunk_id,k):(c,k) for c,k in targets}.values()),()


def select(question,models,ranked,baseline,*,render,limit,lookup=None):
    """Two-hop closure, at most two new chunks, unchanged context byte budget.
    First use Top20, then optionally inspect the already-loaded corpus for
    explicitly missing links only. Never retrieve on an inferred new fact.
    """
    ranked=tuple(ranked[:20]);base=tuple(baseline)
    budget=len(render(base).encode('utf-8'))
    unchanged=Plan(base,before_bytes=budget,after_bytes=budget)
    rmap={c.chunk_id:c for c in ranked}; bmap={c.chunk_id:c for c in base}
    if (not models or len(base)<2 or len(base)>limit or len(rmap)!=len(ranked)
            or len(bmap)!=len(base) or any(rmap.get(k)!=v for k,v in bmap.items())): return unchanged
    a=analyze(question)
    if a.fallback_required or set(a.requested_models)!=set(models) or a.compared_families or 'model_plus_family_common' in a.relation_types:
        return unchanged
    terms=_terms(question)
    if not terms or 'evidence_risk' in a.question_intents:return unchanged
    reqs=_requirements(a)
    if len(reqs)>8:return unchanged
    reqids=tuple(r.requirement_id for r in reqs)
    def coverage(cs):
        return {r.requirement_id for r in reqs if any(_matches(r,c) for c in cs)}
    def lexical(cs):
        return {(m,t) for c in cs for m in set(models)&set(c.applicable_models) for t in _relevant(c.text,terms)}
    oldcov=coverage(base); oldlex=lexical(base)
    # Only source-relevant roots, not arbitrary references in boilerplate.
    roots=[(c,m) for c in base for m in models if m in c.applicable_models and
           (len(_relevant(c.text,terms))>=2 or any(r.model==m and _matches(r,c) for r in reqs))]
    external=None
    def pool_for(root,model,depth):
        nonlocal external
        found,missing=_links(root,model,ranked,question,inherited=depth>0)
        if missing and lookup is not None:
            if external is None:
                external=tuple(lookup())
                if len(external)>10000 or len({c.chunk_id for c in external})!=len(external):external=()
                else:
                    emap={c.chunk_id:c for c in external}
                    if any(emap.get(k)!=v for k,v in rmap.items()):external=()
            if external: found,missing=_links(root,model,external,question,inherited=depth>0)
        return found,missing
    edges=[]; nodes=dict(bmap); protected={base[0].chunk_id}; unresolved=[]
    # Protect all accepted roots and targets. A missing second hop makes the
    # whole candidate incomplete, so no partly connected replacement.
    frontier=[(c,m,0,(c.chunk_id,)) for c,m in roots]
    seen=set()
    while frontier:
        root,m,depth,path=frontier.pop(0)
        state=(root.chunk_id,m)
        if state in seen:continue
        seen.add(state)
        if len(seen)>32:return unchanged
        found,missing=pool_for(root,m,depth)
        if missing: unresolved.extend(missing);continue
        for c,kind in found:
            if c.chunk_id in path:continue
            if depth>=2:unresolved.append('hop_limit');continue
            edges.append(Edge(root.chunk_id,c.chunk_id,kind,m));nodes[c.chunk_id]=c
            protected.update((root.chunk_id,c.chunk_id))
            frontier.append((c,m,depth+1,(*path,c.chunk_id)))
    if unresolved:
        return Plan(base,'unresolved_dependency',required=reqids,covered=tuple(sorted(oldcov)),before_bytes=budget,after_bytes=budget,unresolved=tuple(dict.fromkeys(unresolved)))
    # Separate model/item requirements; if a unique matching row is absent,
    # nominate it from original ranks. Do not choose between conflicting rows.
    if len(reqs)>=2:
        for r in reqs:
            if r.requirement_id in oldcov:continue
            candidates=[c for c in ranked if _matches(r,c)]
            if not candidates:continue
            signatures={(_norm(c.text),c.document_id,c.section) for c in candidates}
            if len(signatures)!=1:continue
            c=candidates[0]; nodes[c.chunk_id]=c;protected.add(c.chunk_id)
    added=set(nodes)-set(bmap)
    if not added or len(added)>2:return unchanged
    # New independent rows must also carry their explicit dependencies; do
    # not bypass the graph by adding an incomplete standalone table row.
    for cid in tuple(added):
        if any(e.target==cid for e in edges):continue
        c=nodes[cid]
        for m in set(models)&set(c.applicable_models):
            found,missing=pool_for(c,m,0)
            if missing or any(x.chunk_id not in nodes for x,_ in found):return unchanged
            for x,k in found:edges.append(Edge(cid,x.chunk_id,k,m));protected.add(x.chunk_id)
    newcov=coverage(tuple(nodes.values()))
    if not edges and not oldcov<newcov:return unchanged
    # Evict only contained copies or unrelated plain prose with no question
    # term hit. No steps, notes, table rows, or unique model coverage removed.
    victims=[]
    for c in base[1:]:
        if c.chunk_id in protected:continue
        if (_redundant(c,tuple(x for x in base if x.chunk_id!=c.chunk_id)) or
            (c.chunk_type=='text' and not _relevant(c.text,terms) and not _REFERENCE.search(c.text)
             and not _notes(c) and c.section not in {nodes[i].section for i in protected} and
             not re.search(r'주의|경고|위험|하지\s*마|반드시|\d',c.text))): victims.append(c.chunk_id)
    count=max(0,len(base)+len(added)-min(limit,len(base)))
    order={c.chunk_id:i for i,c in enumerate(ranked)}
    trials=[]
    for removed in combinations(victims,count):
        trial=tuple(sorted((c for cid,c in nodes.items() if cid not in removed),key=lambda c:(order.get(c.chunk_id,100),c.document_id,c.pdf_page,c.chunk_id)))
        cov=coverage(trial); size=len(render(trial).encode('utf-8'))
        if size>budget or not oldcov<=cov or not oldlex<=lexical(trial):continue
        if not {m for c in base for m in set(models)&set(c.applicable_models)} <= {m for c in trial for m in set(models)&set(c.applicable_models)}:continue
        if not protected<={c.chunk_id for c in trial}:continue
        # Never evict an exact copy if the containing copy is also removed.
        if any(_relevant(bmap[x].text,terms) and not _redundant(bmap[x],trial) for x in removed):continue
        trials.append((size,removed,trial,cov))
    if not trials:return unchanged
    size,removed,trial,cov=min(trials,key=lambda t:(-len(t[3]),t[0],t[1]))
    return Plan(trial,'bounded_dependency_coverage',tuple(dict.fromkeys(edges)),reqids,tuple(sorted(cov)),tuple(sorted(added)),tuple(removed),budget,size)
