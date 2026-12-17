"""Check retail 2.12 pool census snapshots and normalise them into per-label slot bindings.

Snapshots are the private `pool-census-NNN.json` files the lab-only observer writes
(docs/v212-pool-census.md). They come from running the game: keep them and every output of this tool
in private directories, never in Git.

Each snapshot is re-checked:
- every row's packed ID encodes its family and slot;
- the rows are exactly the set bits of the allocation bitmap.
A vehicle, emplacement or turret family (1, 2, 14, 21) whose object IDs do not encode its family and
slot is excluded from that snapshot (`server_replicated_suspect`: likely entities our server replicates)
instead of rejecting the snapshot.

A partial settle (the map still loading) is superseded by the next settled snapshot of the same run
directory and label when that one holds a strict superset of its rows in the settle families 13, 39, 45
and 14; it and the timed snapshots before the next settle are left out and listed under `superseded`.

Snapshots are then grouped by label (the operator's `census-label.txt`, for example
`dom/baku/<row>/join2`). Every selected family's slot-to-token table is compared across the group,
and one `mag_v212_pool_census_bindings` file is written per label:

    {"format": "mag_v212_pool_census_bindings", "schema_version": 1, "label": "...",
     "source_image_sha256": "705a6ec6...", "trigger": "settled",
     "snapshots": [{"file": "...", "sha256": "...", "sequence": 1, "utc": "..."}],
     "families": {"13": {"consistent": true, "observations": 3,
                         "rows": [{"slot": 0, "packed_id": "0x0d800000", "token": "0x..."}],
                         "variants": []}},
     "consistent": true, "excluded": [{"file": "...", "type": 45, "reason": "..."}]}

`rows` is null for an inconsistent family; `variants` then lists each distinct table with the
snapshots that produced it. Joining tokens to authored level data is left to the consumer.

Further fields:
- `row`: the label `<mode>/<map>/<profile_id>` as structured fields (mode, map, profile_id,
  attack_faction, defend_faction and their names; factions Valor 0, Raven 1, SVER 2), with
  `canonical_label`. The PC operator's form `sabotage/cosmodrome/<profile_id>` reads as
  `sab/mag_cosmodrome_final/<profile_id>`. It is null, with `row_error`, when the label does not parse.
- `token_semantics`: every `token` is the authored instance name token. The engine copies the name
  token of the creating ObjectCreationInfo into the element (+0x14). No other authored name or hash
  is kept in the element identity block.
- Per row, `family`, and `allocation_ordinal` where the order is derivable.
- Per row, `decoded`: the IDs and flags the observer read. Each `<name>_handle` field becomes
  `<name>`, resolved to the `{family, slot, token}` of the element owning that handle: objective
  `forward_spawn`, spawn point `linked`. A link is null for a zero handle and `unresolved` when it
  cannot be resolved.
  - The other fields: objective `state`, `owner_team` and `fsp_type`; spawn point `enabled` and
    `spawn_type`.
  - Objectives also get `net_index`, which is the pool slot, and every row gets `authored_id`
    (always null, as the element keeps no authored u16).
  - `handle` is `{index, salt}`. The index is a handle-table index, not the pool slot, and it changes
    per process; it is null when the snapshots differ. `handle_observations` lists each one.
  - If the snapshots disagree on anything else, `decoded` is null and `decoded_observations` lists
    them.
- `decoded.position` `[x, y, z]` for families 13, 39 and 45, and `decoded.triggers` on objectives: the
  ordered trigger name tokens (see docs/v212-pool-census.md; `--expected` or `--trigger-name-offset`).
- `--trigger timed` selects the timed snapshots taken after each settled one and writes one document per
  offset, with a top-level `offset_ms` (`<label>.t<offset_ms>.bindings.json`).
- Per family, `kind` for known families, and `allocation`. The 2.12 entity manager gives an element
  the lowest clear slot of its pool (bitmap words 0..31, least significant bit first) unless its
  creator names an explicit slot. A pool whose slots are exactly 0..n-1 therefore has allocation
  order equal to slot order, provided nothing was freed and re-used during the load and no explicit
  slots were requested. Any hole proves otherwise, and the order is then reported as not derivable
  from one snapshot.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys

FORMAT='mag_v212_pool_census'
ELF_SHA256='705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
OBJECT_ID_TAG=0x800000
HEX32=re.compile(r'0x[0-9a-f]{8}\Z')
DEFAULT_FAMILIES=(13,39,45,14,2,1,21)
FAMILY_KINDS={1:'ground_vehicle',2:'helo_vehicle',3:'character',13:'objective',14:'defensive_emplacement',
    21:'turret',39:'spawn_point',45:'supply_point'}
FACTIONS={'Valor':0,'Raven':1,'SVER':2}
FACTION_NAMES={v:k for k,v in FACTIONS.items()}
MODES={'sab':0,'acq':1,'dom':2}
# The PC operator's label form names the mode in full and the map by its short name
# (`sabotage/cosmodrome/<profile>`); parse_row reads it as `sab/mag_cosmodrome_final/<profile>`.
MODE_ALIASES={'sabotage':'sab','acquisition':'acq','domination':'dom'}
# The observer's settle families (census_settle_types): `settle_allocated` counts their rows.
SETTLE_FAMILIES=(13,39,45,14)
# Vehicle, emplacement and turret families can hold server-replicated entities whose object IDs are
# the server's own handles, not `type<<24|0x800000|slot` (seen on Acquisition for ground 1 and
# emplacement 14). Such a family is excluded from that snapshot instead of rejecting the snapshot.
REPLICATED_CANDIDATES=(1,2,14,21)
REPLICATED_REASON='server_replicated_suspect: object IDs do not encode family/slot'
# The defending (owning) faction of each Sabotage/Acquisition/Domination map, as the server's row ids
# name it (modeN-attackA-defendD; Domination rows name only the attacker).
MAP_OWNER={'mag_kennicott_final':0,'mag_remote_comms_final':1,'mag_cosmodrome_final':2,
    'mag_alaska_subpen_final':0,'mag_panama_military_base_final':1,'mag_voz_final':2,
    'mag_unalaska_final':0,'mag_canal_final':1,'mag_baku_final':2}
TOKEN_SEMANTICS=('authored instance name token (util::Token hash of the level instance name), copied by the '
    'engine from the creating ObjectCreationInfo name into element +0x14; the element identity block holds '
    'no other authored name or hash')
ALLOCATION_RULE=('lowest clear slot (bitmap words 0..31, least significant bit first) unless the creator names '
    'an explicit slot')
PROFILE=re.compile(r'mode([0-9])-attack([0-2])-defend([0-2])\Z')
MAX_SNAPSHOT_BYTES=64*1024*1024


def _hex32(value,what):
    if not isinstance(value,str) or not HEX32.match(value):raise ValueError(f'{what} is not a 0x-prefixed 32-bit hex value')
    return int(value,16)


def _uint(value,what,limit=2**32-1):
    if type(value) is not int or not 0<=value<=limit:raise ValueError(f'{what} is not an unsigned integer')
    return value


def _foreign_ids(t,rows):
    """True when a row's object ID does not encode this family and its slot (or the observer flagged it)."""
    for row in rows:
        if row.get('id_mismatch'):return True
        slot,object_id=row.get('slot'),row.get('object_id')
        if type(slot) is not int or not isinstance(object_id,str) or not HEX32.match(object_id):continue
        if int(object_id,16)!=(t<<24|OBJECT_ID_TAG|slot):return True
    return False


def load_snapshot(path):
    """Returns (snapshot, sha256, {type: (rows, reason_or_None)}). Raises ValueError for a malformed file."""
    raw=Path(path).read_bytes()
    if len(raw)>MAX_SNAPSHOT_BYTES:raise ValueError('snapshot exceeds the size cap')
    snap=json.loads(raw)
    if not isinstance(snap,dict) or snap.get('format')!=FORMAT or snap.get('schema_version')!=1:
        raise ValueError('not a mag_v212_pool_census schema 1 snapshot')
    if snap.get('image',{}).get('elf_sha256')!=ELF_SHA256:raise ValueError('snapshot names another engine image')
    if snap.get('trigger') not in ('settled','request','timed'):raise ValueError('unknown snapshot trigger')
    if snap.get('label') is not None and not isinstance(snap['label'],str):raise ValueError('label must be a string or null')
    changed=set(snap.get('changed_types',[]))
    families={}
    for fam in snap.get('families',[]):
        t=_uint(fam.get('type'),'family type',255)
        if t in families:raise ValueError(f'duplicate family {t}')
        if not fam.get('configured'):continue
        reason=None
        if fam.get('errors'):reason='; '.join(fam['errors'])
        elif t in changed:reason='pool record changed while it was read'
        elif snap.get('integrity') not in ('headers_unchanged','headers_changed'):reason='integrity not observed'
        if reason is None and t in REPLICATED_CANDIDATES and _foreign_ids(t,fam.get('rows',[])):
            reason=REPLICATED_REASON
        rows=[];details={}
        if reason is None:
            capacity=_uint(fam.get('capacity'),'capacity',1024)
            bitmap=bytes.fromhex(fam.get('bitmap_hex',''))
            if len(bitmap)!=128:raise ValueError(f'family {t} bitmap is not 32 words')
            set_bits={32*w+b for w in range(32) for b in range(32)
                      if int.from_bytes(bitmap[4*w:4*w+4],'big')>>b&1}
            slots=[]
            for row in fam.get('rows',[]):
                slot=_uint(row.get('slot'),'slot',capacity-1 if capacity else 0)
                if 'error' in row:raise ValueError(f'family {t} row {slot} has an error but the family has none')
                packed=_hex32(row.get('object_id'),'object_id');token=_hex32(row.get('token'),'token')
                if packed!=(t<<24|OBJECT_ID_TAG|slot):raise ValueError(f'family {t} slot {slot} packed ID does not encode it')
                if row.get('id_mismatch'):raise ValueError(f'family {t} slot {slot} marked id_mismatch')
                fields=row.get('fields',{})
                if not isinstance(fields,dict) or any(not isinstance(k,str) or type(v) is not int or not 0<=v<2**32
                                                      for k,v in fields.items()):
                    raise ValueError(f'family {t} slot {slot} has malformed decoded fields')
                details[slot]=dict(fields)
                hits=row.get('triggers')
                if hits is not None:
                    if not isinstance(hits,list):raise ValueError(f'family {t} slot {slot} has malformed trigger hits')
                    for hit in hits:
                        for key in ('offset','depth','index'):_uint(hit.get(key),'trigger '+key)
                    details[slot]['__trigger_hits']=hits
                slots.append(slot);rows.append(dict(slot=slot,packed_id=f'0x{packed:08x}',token=f'0x{token:08x}'))
            if slots!=sorted(set(slots)):raise ValueError(f'family {t} rows are not in strictly increasing slot order')
            if set(slots)!=set_bits:raise ValueError(f'family {t} rows differ from the allocation bitmap')
            if fam.get('allocated')!=len(rows):raise ValueError(f'family {t} allocated count differs from its rows')
        families[t]=(rows,reason,details)
    for obj in snap.get('trigger_objects',[]):
        _uint(obj.get('handle'),'trigger object handle')
    return snap,hashlib.sha256(raw).hexdigest(),families


def trigger_bodies(snap,families):
    """{trigger handle: object bytes} from a snapshot's trigger hits and handle-table trigger objects (raw mode)."""
    bodies={}
    hits=[h for rows,_,details in families.values() for d in details.values() for h in d.get('__trigger_hits',[])]
    for item in hits+snap.get('trigger_objects',[]):
        if 'handle' in item and 'object_hex' in item:bodies[item['handle']]=bytes.fromhex(item['object_hex'])
    return bodies


def find_name_offset(bodies,expected_tokens):
    """The trigger object offset whose word names authored triggers most often (None if no unique best)."""
    if not bodies or not expected_tokens:return None,0
    width=min(len(b) for b in bodies)
    scores={off:sum(1 for b in bodies if struct.unpack_from('>I',b,off)[0] in expected_tokens)
            for off in range(0,width-3,4)}
    best=max(scores.values())
    winners=[off for off,score in scores.items() if score==best]
    return (winners[0],best) if best and len(winners)==1 else (None,best)


def objective_triggers(hits,bodies,name_offset):
    """Ordered trigger name tokens for one objective, or (None, reason)."""
    if not hits:return [],None
    deep=[h for h in hits if h['depth']==1]
    if deep:
        containers={}
        for h in deep:containers.setdefault(h['offset'],[]).append(h)
        offset=max(sorted(containers),key=lambda o:len(containers[o]))
        chosen=sorted(containers[offset],key=lambda h:h['index'])
    else:chosen=sorted(hits,key=lambda h:h['offset'])
    if name_offset is None:return None,'trigger name offset unknown (needs raw family 13 and --expected)'
    names=[]
    for h in chosen:
        body=bodies.get(h.get('handle'))
        if body is None or len(body)<name_offset+4:return None,'trigger object body not captured'
        names.append(f"0x{struct.unpack_from('>I',body,name_offset)[0]:08x}")
    return names,None


def nearest_placement(decoded,placements):
    """The authored supply placement nearest to a decoded position, with its distance and the runner-up's."""
    position=(decoded or {}).get('position')
    if not position or not placements:return None
    ranked=sorted((sum((a-b)**2 for a,b in zip(position,p['center']))**0.5,p) for p in placements
                  if isinstance(p.get('center'),list) and len(p['center'])==3)
    if not ranked:return None
    distance,best=ranked[0]
    return dict(token=best.get('token'),authored_order=best.get('authored_order'),distance_m=round(distance,4),
                next_distance_m=round(ranked[1][0],4) if len(ranked)>1 else None)


def handle_index(families):
    """{own handle: (family, slot, token)} for handles held by exactly one element of a snapshot."""
    seen={}
    for t,(rows,reason,details) in families.items():
        for row in rows:
            h=details.get(row['slot'],{}).get('handle',0)
            if h:seen.setdefault(h,[]).append(dict(family=t,slot=row['slot'],token=row['token']))
    return {h:v[0] for h,v in seen.items() if len(v)==1}


# Families whose network object is bound by the entity's own ObjectID (vslot 53 returns +0x18), so the
# network index is the pool slot. Objectives: the binder at 0x501a88 calls it before AllocAt.
NET_INDEX_IS_SLOT=(13,)


def observed(t,slot,details,index,bodies=None,name_offset=None):
    """`decoded` for one element: its stable fields and resolved links, and its per-process handle."""
    decoded={}
    for name,value in details.items():
        if name=='handle' or name.startswith('__') or name.startswith('position_'):continue
        if name.endswith('_handle'):
            decoded[name[:-len('_handle')]]=None if not value else index.get(value,'unresolved')
        else:decoded[name]=value
    if all(f'position_{a}' in details for a in 'xyz'):
        decoded['position']=[struct.unpack('>f',struct.pack('>I',details[f'position_{a}']))[0] for a in 'xyz']
    if '__trigger_hits' in details:
        names,reason=objective_triggers(details['__trigger_hits'],bodies or {},name_offset)
        decoded['triggers']=names
        if reason:decoded['triggers_error']=reason
    if t in NET_INDEX_IS_SLOT:decoded['net_index']=slot
    decoded['authored_id']=None  # no authored u16 is kept in the element; see token for the authored identity
    h=details.get('handle')
    return decoded,(None if h is None else dict(index=h>>16,salt=h&0xffff))


def _label_name(label):
    return re.sub(r'[^A-Za-z0-9._-]+','_',label).strip('_') or 'unlabelled'


def canonical_label(label):
    """`sab|acq|dom/mag_<map>_final/<profile>` for a label in the PC operator's form
    (`sabotage|acquisition|domination/<map>/<profile>`); any other label is returned unchanged."""
    parts=label.split('/')
    if len(parts)!=3:return label
    mode,map_name,profile=parts
    if mode not in MODE_ALIASES:return label
    if map_name and not map_name.startswith('mag_'):map_name=f'mag_{map_name}_final'
    return '/'.join((MODE_ALIASES[mode],map_name,profile))


def parse_row(label):
    """Structured row fields for a `<mode>/<map>/<profile_id>` label (or its PC operator form, see
    canonical_label). Raises ValueError if it does not parse."""
    parts=label.split('/')
    if len(parts)!=3 or not all(parts):raise ValueError('label is not <mode>/<map>/<profile_id>')
    canonical=canonical_label(label)
    mode,map_name,profile=canonical.split('/')
    if mode not in MODES:raise ValueError(f'unknown mode {mode!r}')
    if not re.fullmatch(r'mag_[a-z0-9_]+_final',map_name):raise ValueError(f'unknown map name form {map_name!r}')
    owner=MAP_OWNER.get(map_name)
    match=PROFILE.match(profile)
    if match:
        mode_enum,attack,defend=map(int,match.groups())
        if mode_enum!=MODES[mode]:raise ValueError('profile mode differs from the label mode')
        if owner is not None and defend!=owner:raise ValueError('profile defender is not the map owner')
    elif profile.startswith(map_name+'-') and profile[len(map_name)+1:] in FACTIONS:
        attack,defend=FACTIONS[profile[len(map_name)+1:]],owner
        if defend is None:raise ValueError('no known owner for this map')
        if attack==defend:raise ValueError('attacker is the map owner')
    else:raise ValueError(f'unknown profile id form {profile!r}')
    if attack==defend:raise ValueError('attacker and defender are the same faction')
    return dict(mode=mode,mode_enum=MODES[mode],map=map_name,profile_id=profile,
        attack_faction=attack,attack_faction_name=FACTION_NAMES[attack],
        defend_faction=defend,defend_faction_name=FACTION_NAMES[defend],canonical_label=canonical)


def allocation(rows):
    """Allocation order evidence for one family's rows (in slot order)."""
    slots=[r['slot'] for r in rows]
    contiguous=slots==list(range(len(slots)))
    return dict(rule=ALLOCATION_RULE,contiguous_from_zero=contiguous,
        order='ascending_slot' if contiguous else 'not_derivable_from_one_snapshot')


def _with_ordinals(t,rows,observations=None):
    contiguous=allocation(rows)['contiguous_from_zero']
    out=[]
    for i,r in enumerate(rows):
        row=dict(family=t,slot=r['slot'],packed_id=r['packed_id'],token=r['token'],
                 allocation_ordinal=i if contiguous else None)
        seen=(observations or {}).get(r['slot'],[])
        if seen:
            same=all(o['decoded']==seen[0]['decoded'] for o in seen)
            handles=[dict(file=o['file'],**o['handle']) for o in seen if o['handle']]
            same_handle=len({(h['index'],h['salt']) for h in handles})==1 and len(handles)==len(seen)
            decoded=dict(seen[0]['decoded']) if same else None
            if decoded is not None:
                decoded['handle']=dict(index=handles[0]['index'],salt=handles[0]['salt']) if same_handle else None
            row['decoded']=decoded
            if not same:row['decoded_observations']=[dict(file=o['file'],decoded=o['decoded']) for o in seen]
            row['handle_observations']=handles
        out.append(row)
    return out


def settle_rows(fams):
    """The (family, slot, token) rows of a snapshot's settle families (those it could read)."""
    return {(t,r['slot'],r['token']) for t,(rows,reason,_) in fams.items() if t in SETTLE_FAMILIES and reason is None
            for r in rows}


def superseded_snapshots(loaded):
    """{path: record} of partial settles and the timed snapshots taken after them.

    Per run directory (one process) and label, in sequence order: a settled snapshot whose settle-family rows
    are a strict subset of the next settled snapshot's was taken while the map was still loading (the observer
    settles again once more entities exist). It and the timed snapshots before the next settle are left out,
    so each join keeps the settled snapshot with the highest `settle_allocated`."""
    runs={}
    for path,snap,_,fams in loaded:
        runs.setdefault((path.parent,snap.get('label') or 'unlabelled'),[]).append((path,snap,fams))
    out={}
    for members in runs.values():
        members.sort(key=lambda m:m[1]['sequence'])
        settles=[m for m in members if m[1]['trigger']=='settled']
        for (path,snap,fams),(next_path,next_snap,next_fams) in zip(settles,settles[1:]):
            rows,next_rows=settle_rows(fams),settle_rows(next_fams)
            if not rows<next_rows:continue
            for other,other_snap,_ in members:
                if snap['sequence']<=other_snap['sequence']<next_snap['sequence'] and other_snap['trigger'] in ('settled','timed'):
                    out[other]=dict(file=other.name,trigger=other_snap['trigger'],
                        reason='partial settle superseded by the next settled snapshot' if other==path
                        else 'timed snapshot after a superseded partial settle',
                        settle_allocated=len(rows),next_file=next_path.name,next_settle_allocated=len(next_rows))
    return out


def normalise(paths,families=DEFAULT_FAMILIES,trigger='settled',expected=None,trigger_name_offset=None):
    """Returns {key: bindings document} for the snapshots at `paths`. The key is the label, and for
    `trigger='timed'` the label and the offset (`<label>@<offset_ms>ms`): one document per timed offset.

    `expected` is an optional {map: mag_v212_census_expected_tokens document}; its trigger tokens locate the
    trigger name word when `trigger_name_offset` is not given."""
    loaded=[(path,*load_snapshot(path)) for path in sorted(Path(p) for p in paths)]
    superseded=superseded_snapshots(loaded)
    groups={}
    for path,snap,digest,fams in loaded:
        if trigger!='any' and snap['trigger']!=trigger:continue
        if path in superseded:continue
        label=snap.get('label') or 'unlabelled'
        offset=snap.get('offset_ms') if trigger=='timed' else None
        if trigger=='timed':_uint(offset,'timed snapshot offset_ms')
        groups.setdefault((label,offset),[]).append((path,snap,digest,fams,handle_index(fams)))
    out={}
    for (label,offset),members in groups.items():
        doc=dict(format='mag_v212_pool_census_bindings',schema_version=1,label=label,
            source_image_sha256=ELF_SHA256,trigger=trigger,
            snapshots=[dict(file=p.name,sha256=d,sequence=s['sequence'],utc=s.get('utc'),trigger=s['trigger'],
                            **({'offset_ms':s['offset_ms']} if s.get('offset_ms') is not None else {}))
                       for p,s,d,_,_ in members],
            families={},consistent=True,excluded=[],token_semantics=TOKEN_SEMANTICS,
            superseded=[record for path,record in sorted(superseded.items())
                        if (loaded_label(loaded,path))==label])
        if offset is not None:doc['offset_ms']=offset
        try:doc.update(row=parse_row(label),row_error=None)
        except ValueError as error:doc.update(row=None,row_error=str(error))
        bodies_by_member=[trigger_bodies(snap,fams) for _,snap,_,fams,_ in members]
        name_offset,basis=trigger_name_offset,'given'
        if name_offset is None:
            tokens=set()
            for exp in (expected or {}).values():
                if doc['row'] and exp.get('map')!=doc['row']['map']:continue
                tokens.update(int(x,16) for x in (exp.get('trigger') or []))
                for obj in exp.get('objective',{}).values():
                    tokens.update(int(x,16) for x in (obj.get('triggers') or []))
            name_offset,score=find_name_offset([b for bodies in bodies_by_member for b in bodies.values()],tokens)
            basis=f'expected trigger tokens matched {score} object(s)' if name_offset is not None else 'not found'
        doc['trigger_name']=dict(offset=name_offset,basis=basis)
        selected=sorted(set(families) if families else {t for _,_,_,f,_ in members for t in f})
        for t in selected:
            variants=[]
            for (path,_,_,fams,index),bodies in zip(members,bodies_by_member):
                if t not in fams:continue
                rows,reason,details=fams[t]
                if reason:
                    doc['excluded'].append(dict(file=path.name,type=t,reason=reason));continue
                for v in variants:
                    if v['rows']==rows:v['snapshots'].append(path.name);break
                else:
                    v=dict(rows=rows,snapshots=[path.name],observations={});variants.append(v)
                for slot,d in details.items():
                    if d:
                        decoded,handle=observed(t,slot,d,index,bodies,name_offset)
                        v['observations'].setdefault(slot,[]).append(dict(file=path.name,decoded=decoded,handle=handle))
            if not variants:continue
            consistent=len(variants)==1
            doc['families'][str(t)]=dict(family=t,kind=FAMILY_KINDS.get(t),consistent=consistent,
                observations=sum(len(v['snapshots']) for v in variants),
                rows=_with_ordinals(t,variants[0]['rows'],variants[0]['observations']) if consistent else None,
                allocation=allocation(variants[0]['rows']) if consistent else None,
                variants=[] if consistent else [dict(rows=_with_ordinals(t,v['rows'],v['observations']),
                    allocation=allocation(v['rows']),snapshots=v['snapshots']) for v in variants])
            doc['consistent']=doc['consistent'] and consistent
        placements=(expected or {}).get(doc['row']['map'] if doc['row'] else None,{}).get('supply_placements') or []
        for row in (doc['families'].get('45',{}).get('rows') or []):
            row['supply_placement']=nearest_placement(row.get('decoded'),placements)
        out[label if offset is None else f'{label}@{offset}ms']=doc
    return out


def loaded_label(loaded,path):
    return next((snap.get('label') or 'unlabelled') for p,snap,_,_ in loaded if p==path)


def output_name(doc):
    """`<label>.bindings.json`, or `<label>.t<offset_ms>.bindings.json` for a timed document."""
    suffix=f".t{doc['offset_ms']}" if doc.get('offset_ms') is not None else ''
    return f"{_label_name(doc['label'])}{suffix}.bindings.json"


def _snapshot_paths(inputs):
    paths=[]
    for item in inputs:
        item=Path(item)
        paths+=sorted(item.glob('pool-census-*.json')) if item.is_dir() else [item]
    return paths


def summary(paths):
    lines=[]
    for path in paths:
        try:snap,_,fams=load_snapshot(path)
        except (OSError,ValueError) as error:
            lines.append(f'{path.name}: REJECTED {error}');continue
        counts=' '.join(f'{t}:{len(r)}' + ('!' if why else '') for t,(r,why,_) in sorted(fams.items()) if r or why)
        lines.append(f"{path.name}: label={snap.get('label')} trigger={snap['trigger']} "
                     f"integrity={snap.get('integrity')} errors={len(snap.get('errors',[]))} {counts}")
    return lines


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('inputs',nargs='+',help='snapshot files or run directories')
    parser.add_argument('--out',type=Path,help='new directory for <label>.bindings.json files')
    parser.add_argument('--families',default=','.join(map(str,DEFAULT_FAMILIES)),
        help="comma-separated family numbers, or 'all' (default: %(default)s)")
    parser.add_argument('--trigger',choices=('settled','timed','request','any'),default='settled')
    parser.add_argument('--summary',action='store_true',help='print one line per snapshot and stop')
    parser.add_argument('--expected',type=Path,nargs='*',default=[],
        help='mag_v212_census_expected_tokens files; their trigger tokens locate the trigger name word')
    parser.add_argument('--trigger-name-offset',type=int,help='trigger object offset of its name token, if known')
    args=parser.parse_args(argv)
    paths=_snapshot_paths(args.inputs)
    if not paths:parser.error('no pool-census snapshots found')
    if args.summary:
        print('\n'.join(summary(paths)));return 0
    if not args.out:parser.error('--out is required unless --summary is given')
    try:
        families=() if args.families=='all' else tuple(int(x) for x in args.families.split(','))
        expected={}
        for path in args.expected:
            doc=json.loads(path.read_text())
            if doc.get('format')!='mag_v212_census_expected_tokens':raise ValueError(f'{path} is not an expected-tokens file')
            expected[doc.get('map')]=doc
        docs=normalise(paths,families,args.trigger,expected,args.trigger_name_offset)
    except (OSError,ValueError) as error:
        parser.exit(1,f'{error}\n')
    if args.out.exists():parser.exit(1,f'{args.out} already exists\n')
    args.out.mkdir(parents=True)
    for _,doc in sorted(docs.items()):
        target=args.out/output_name(doc)
        if target.exists():parser.exit(1,f'two labels normalise to {target.name}\n')
        target.write_text(json.dumps(doc,indent=1,sort_keys=True)+'\n')
        bad=[t for t,f in doc['families'].items() if not f['consistent']]
        print(f"{target.name}: snapshots={len(doc['snapshots'])} families={len(doc['families'])} "
              f"consistent={doc['consistent']}{' inconsistent=' + ','.join(bad) if bad else ''} excluded={len(doc['excluded'])}")
    return 0


if __name__=='__main__':sys.exit(main())
