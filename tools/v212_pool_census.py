"""Check retail 2.12 pool census snapshots and normalise them into per-label slot bindings.

Snapshots are the private `pool-census-NNN.json` files the lab-only observer writes
(docs/v212-pool-census.md). They come from running the game: keep them and every output of this tool
in private directories, never in Git.

Each snapshot is re-checked:
- every row's packed ID encodes its family and slot;
- the rows are exactly the set bits of the allocation bitmap.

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
  attack_faction, defend_faction and their names; factions Valor 0, Raven 1, SVER 2). An Escalation row
  has `factions`, each team slot's faction in team order, instead of the attacker and defender fields.
  It is null, with `row_error`, when the label does not parse.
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
  ordered trigger name tokens (see docs/v212-pool-census.md; `--expected` or `--trigger-name-offset`). They are
  read only from the objective's own trigger array (+404), from entry 0 to the array's count, or to the first
  gap when the snapshot has no count. `trigger_rule` records the array offset and which bound was used. Trigger
  hits that older observers recorded at any other place are ignored.
- Per row, `trigger_rejected`: array entries left out of `decoded.triggers` because the trigger names another
  objective as its owner (its word at +172), each with `file`, `index`, `owner` and `token`.
  `trigger_rule.owner_check` counts the entries that matched, were rejected, or were `unchecked` because the
  file holds no body for the trigger; an unchecked entry rests on the array rule alone.
- Per row, `source`. `level` means the element took an automatic slot: its ObjectID carries the
  local tag, `type<<24 | 0x800000 | slot`. `replicated` means its creator named the slot, so the ObjectID
  is untagged, `type<<24 | slot`. Vehicles (1) and emplacements (14) carry that untagged form as their network
  handle, so their slot is the server's choice and is not 2.12 client data. Links (`linked`, `forward_spawn`)
  give their target's `source` too. A family with named slots reports `allocation.order` `creator_named_slots`.
- `superseded`: settled snapshots that caught a pause in a map load. The next settled snapshot of the same
  process and label held a strict superset of their objective, spawn, supply and emplacement rows. They are
  left out of the tables and listed with the snapshot that replaced them.
- Per row, `raw_fields`: decoded fields taken from the private raw element body because the observer that
  wrote the snapshot predates them (for example spawn `active`/`team` from family 39 bodies). The observer's
  own decoded value wins when both exist; a differing raw value is listed in `raw_mismatch`.
- `--trigger timed` writes one document per label and timed offset (`<label>.t<offset_ms>.bindings.json`,
  with a top-level `offset_ms`); it selects the timed snapshots taken after each settled one (`offset_ms`).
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
if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.v212_pool_census_profile import ALL as _ALL_FAMILIES, FIELDS as _PROFILE_FIELDS, TRIGGER_SCAN as _TRIGGER_SCAN

FORMAT='mag_v212_pool_census'
ELF_SHA256='705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
OBJECT_ID_TAG=0x800000
HEX32=re.compile(r'0x[0-9a-f]{8}\Z')
DEFAULT_FAMILIES=(13,39,45,14,2,1,21)
# Family kinds, from the class names in the 2.12 type registration (0x5670c).
FAMILY_KINDS={1:'ground_vehicle',2:'helo_vehicle',3:'character',4:'mine',5:'damage_volume',8:'game_state',
    9:'squad',10:'game_observer',11:'platoon',12:'company',13:'objective',14:'defensive_emplacement',
    21:'turret',37:'fixed_wing_vehicle',39:'spawn_point',44:'animated_object',45:'supply_point',
    46:'object_container',48:'game_info',49:'motion_driver',55:'area_node'}
FACTIONS={'Valor':0,'Raven':1,'SVER':2}
FACTION_NAMES={v:k for k,v in FACTIONS.items()}
# The server's internal game types (its 2.12 boundary renumbers them; on the wire Escalation is 1 and
# Interdiction 3).
MODES={'sab':0,'acq':1,'dom':2,'esc':4,'int':5}
MODE_ALIASES={'sabotage':'sab','acquisition':'acq','domination':'dom','escalation':'esc',
    'interdiction':'int'}
# Labels may name a map by its short form (`voz` for mag_voz_final).
# The PC labels also use these shorter forms.
MAP_ALIASES={'subpen':'alaska_subpen','panama':'panama_military_base','remotecomms':'remote_comms'}
MAP_SHORT_NAMES=('kennicott','remote_comms','cosmodrome','alaska_subpen','panama_military_base','voz',
    'unalaska','canal','baku')
# The defending (owning) faction of each Sabotage/Acquisition/Domination map, as the server's row ids
# name it (modeN-attackA-defendD; Domination rows name only the attacker).
MAP_OWNER={'mag_kennicott_final':0,'mag_remote_comms_final':1,'mag_cosmodrome_final':2,
    'mag_alaska_subpen_final':0,'mag_panama_military_base_final':1,'mag_voz_final':2,
    'mag_unalaska_final':0,'mag_canal_final':1,'mag_baku_final':2}
# Interdiction maps by the short name that labels and profile ids use. The map's own faction defends.
# These short names apply to Interdiction labels only.
INTERDICTION_MAPS={f'mag_interdiction_{name.lower()}_final':name.lower() for name in FACTIONS}
INTERDICTION_PROFILE=re.compile(r'interdiction-(valor|raven|sver)-(valor|raven|sver)\Z')
# Escalation maps by short name, and each served map's profile id and faction per team slot. Every map puts
# the factions in its own team order, so a map without a known order is refused.
ESCALATION_MAPS={'silverback':'mag_3fsabotage_valor_final'}
ESCALATION_ROWS={'mag_3fsabotage_valor_final':('escalation-silverback',(1,0,2))}
ESCALATION_UNSERVED=('mag_3fsabotage_raven_final','mag_3f_sabotage_sver_final')
TOKEN_SEMANTICS=('authored instance name token (util::Token hash of the level instance name), copied by the '
    'engine from the creating ObjectCreationInfo name into element +0x14; the element identity block holds '
    'no other authored name or hash')
ALLOCATION_RULE=('lowest clear slot (bitmap words 0..31, least significant bit first) unless the creator names '
    'an explicit slot')
PROFILE=re.compile(r'mode([0-9])-attack([0-2])-defend([0-2])\Z')
TRIGGER_ARRAY_OFFSET=_TRIGGER_SCAN['array_offset']
TRIGGER_OWNER_OFFSET=_TRIGGER_SCAN['owner_offset']
TRIGGER_BOUNDS=('observer_count','raw_body_count','first_gap')
MAX_SNAPSHOT_BYTES=64*1024*1024


def _hex32(value,what):
    if not isinstance(value,str) or not HEX32.match(value):raise ValueError(f'{what} is not a 0x-prefixed 32-bit hex value')
    return int(value,16)


def _uint(value,what,limit=2**32-1):
    if type(value) is not int or not 0<=value<=limit:raise ValueError(f'{what} is not an unsigned integer')
    return value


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
        # Snapshots from builds before the explicit-ID rule flagged untagged IDs (type<<24|slot) as mismatches;
        # those rows are checked below instead.
        errors=[e for e in fam.get('errors',[]) if e!='object ID does not encode type and slot'
                or not all(r.get('object_id')==f'0x{t<<24|r.get("slot",-1):08x}' or not r.get('id_mismatch')
                           for r in fam.get('rows',[]))]
        if errors:reason='; '.join(errors)
        elif t in changed:reason='pool record changed while it was read'
        elif snap.get('integrity') not in ('headers_unchanged','headers_changed'):reason='integrity not observed'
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
                if packed==(t<<24|OBJECT_ID_TAG|slot):id_kind='automatic'
                elif packed==(t<<24|slot):id_kind='explicit'
                else:raise ValueError(f'family {t} slot {slot} packed ID does not encode it')
                fields=row.get('fields',{})
                if not isinstance(fields,dict) or any(not isinstance(k,str) or type(v) is not int or not 0<=v<2**32
                                                      for k,v in fields.items()):
                    raise ValueError(f'family {t} slot {slot} has malformed decoded fields')
                details[slot]=dict(fields)
                # Builds before the spawn-flag fix called the +125 byte `enabled`.
                if t==39 and 'enabled' in details[slot]:
                    details[slot].setdefault('fsp_enabled',details[slot].pop('enabled'))
                prefix=row.get('prefix_hex')
                if isinstance(prefix,str) and prefix:
                    _raw_fields(t,bytes.fromhex(prefix),details[slot])
                    _raw_trigger_count(t,bytes.fromhex(prefix),details[slot])
                    if t in REF_FAMILIES and 'element_refs' not in row:details[slot]['__prefix']=bytes.fromhex(prefix)
                refs=row.get('element_refs')
                if refs is not None:
                    if not isinstance(refs,list):raise ValueError(f'family {t} slot {slot} has malformed element refs')
                    for ref in refs:
                        for key in ('offset','family','slot'):_uint(ref.get(key),'element ref '+key)
                    details[slot]['__refs']=refs
                hits=row.get('triggers')
                if hits is not None:
                    if not isinstance(hits,list):raise ValueError(f'family {t} slot {slot} has malformed trigger hits')
                    for hit in hits:
                        for key in ('offset','depth','index'):_uint(hit.get(key),'trigger '+key)
                    details[slot]['__trigger_hits']=hits
                array=row.get('trigger_array')
                if array is not None:
                    if not isinstance(array,dict) or array.get('offset')!=TRIGGER_ARRAY_OFFSET or ('count' in array)==('error' in array):
                        raise ValueError(f'family {t} slot {slot} has a malformed trigger array')
                    details[slot].pop('__trigger_error',None)  # the observer's own bounds replace the raw body's
                    if 'error' in array:details[slot]['__trigger_error']=str(array['error'])
                    else:details[slot]['__trigger_count']=(_uint(array['count'],'trigger count'),'observer_count')
                slots.append(slot);rows.append(dict(slot=slot,packed_id=f'0x{packed:08x}',token=f'0x{token:08x}',
                                                    id_kind=id_kind))
            if slots!=sorted(set(slots)):raise ValueError(f'family {t} rows are not in strictly increasing slot order')
            if set(slots)!=set_bits:raise ValueError(f'family {t} rows differ from the allocation bitmap')
            if fam.get('allocated')!=len(rows):raise ValueError(f'family {t} allocated count differs from its rows')
        families[t]=(rows,reason,details)
    # Turret parent references from raw bodies, for observers that predate the in-game reference scan.
    ranges=[]
    for fam in snap.get('families',[]):
        if fam.get('configured') and type(fam.get('stride')) is int and fam['stride'] and isinstance(fam.get('storage_ea'),str):
            ranges.append((fam['type'],int(fam['storage_ea'],16),fam['stride'],fam.get('capacity',0)))
    for t,(rows,reason,details) in families.items():
        for slot,d in details.items():
            body=d.pop('__prefix',None)
            if body is None:continue
            refs=[]
            for off in range(0,min(len(body),REF_BYTES)-3,4):
                p=int.from_bytes(body[off:off+4],'big')
                if p<0x10000 or p&3:continue
                for family,storage,stride,capacity in ranges:
                    if storage<=p<storage+capacity*stride and not (p-storage)%stride and (family,(p-storage)//stride)!=(t,slot):
                        refs.append(dict(offset=off,family=family,slot=(p-storage)//stride))
            d['__refs']=refs
            d.setdefault('__raw',[]).append('parent')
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


def trigger_entries(hits,count=None):
    """The hits that are entries of the objective's own trigger array, in index order, or (None, reason).

    These are buffer hits (depth 1) at TRIGGER_ARRAY_OFFSET, from index 0 up to `count`, or up to the first gap
    when the count is unknown. Older observers read 256 bytes from every pointer in the element, so their other
    hits can be another objective's triggers in nearby heap memory."""
    entries={h['index']:h for h in hits if h['offset']==TRIGGER_ARRAY_OFFSET and h['depth']==1}
    if count is None:
        count=0
        while count in entries:count+=1
    missing=next((i for i in range(count) if i not in entries),None)
    if missing is not None:return None,f'trigger array entry {missing} of {count} not captured'
    return [entries[i] for i in range(count)],None


def _body_word(body,offset):
    return None if body is None or offset is None or len(body)<offset+4 else f"0x{struct.unpack_from('>I',body,offset)[0]:08x}"


def check_owners(entries,bodies,owner,name_offset):
    """(kept entries, rejected entries, number unchecked).

    A trigger names its objective's ObjectID at TRIGGER_OWNER_OFFSET. An entry naming another objective is an
    over-read. An entry whose body was not captured cannot be checked and is kept."""
    kept,rejected,unchecked=[],[],0
    for h in entries:
        body=bodies.get(h.get('handle'));named=_body_word(body,TRIGGER_OWNER_OFFSET)
        if named is not None and named!=owner:
            rejected.append(dict(index=h['index'],owner=named,token=_body_word(body,name_offset)));continue
        unchecked+=named is None
        kept.append(h)
    return kept,rejected,unchecked


def objective_triggers(entries,bodies,name_offset):
    """Ordered trigger name tokens for one objective's array entries, or (None, reason)."""
    if not entries:return [],None
    if name_offset is None:return None,'trigger name offset unknown (needs raw family 13 and --expected)'
    names=[_body_word(bodies.get(h.get('handle')),name_offset) for h in entries]
    return (None,'trigger object body not captured') if None in names else (names,None)


def _raw_trigger_count(t,body,details):
    """The objective trigger array's length, (end - begin) / 4, from a raw element body that holds its bounds."""
    if t not in _TRIGGER_SCAN['families'] or len(body)<TRIGGER_ARRAY_OFFSET+8:return
    begin,end=struct.unpack_from('>II',body,TRIGGER_ARRAY_OFFSET)
    if (begin|end)&3 or end<begin or (end and not begin):details['__trigger_error']='array bounds invalid'
    else:details['__trigger_count']=((end-begin)//4,'raw_body_count')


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


def _raw_fields(t,body,details):
    """Decode the profile's fields for family `t` from a raw element body (private raw mode).

    Builds older than a field's addition recorded only raw bytes for it. A field absent from the observer's
    decoded set is taken from the body (listed in `__raw`); where both exist the decoded value is kept and a
    differing raw value is listed in `__raw_mismatch`."""
    taken,mismatch=[],[]
    for family,name,offset,width,_ in _PROFILE_FIELDS:
        if family not in (t,_ALL_FAMILIES) or offset+width>len(body):continue
        value=int.from_bytes(body[offset:offset+width],'big')
        if name not in details:
            details[name]=value;taken.append(name)
        elif details[name]!=value:mismatch.append(dict(field=name,decoded=details[name],raw=value))
    if taken:details['__raw']=taken
    if mismatch:details['__raw_mismatch']=mismatch


def handle_index(families):
    """{own handle: (family, slot, token)} for handles held by exactly one element of a snapshot."""
    seen={}
    for t,(rows,reason,details) in families.items():
        for row in rows:
            h=details.get(row['slot'],{}).get('handle',0)
            if h:seen.setdefault(h,[]).append(dict(family=t,slot=row['slot'],token=row['token'],source=SOURCES[row['id_kind']]))
    return {h:v[0] for h,v in seen.items() if len(v)==1}


# Families whose network object is bound by the entity's own ObjectID (vslot 53 returns +0x18), so the
# network index is the pool slot. Objectives: the binder at 0x501a88 calls it before AllocAt.
NET_INDEX_IS_SLOT=(13,)


PARENT_FAMILIES=(1,2,14,37)
REF_FAMILIES=(21,)
REF_BYTES=512


def slot_index(families):
    """{(family, slot): link target} for every element of a snapshot."""
    return {(t,r['slot']):dict(family=t,slot=r['slot'],packed_id=r['packed_id'],token=r['token'],
                               source=SOURCES[r['id_kind']])
            for t,(rows,_,_) in families.items() for r in rows}


def observed(t,slot,details,index,bodies=None,name_offset=None,slots=None):
    """`decoded` for one element (its stable fields and resolved links), its per-process handle, and its trigger
    owner check (None when it holds no trigger entries to check)."""
    decoded={};owners=None
    for name,value in details.items():
        if name=='handle' or name.startswith('__') or name.startswith('position_'):continue
        if name.endswith('_handle'):
            decoded[name[:-len('_handle')]]=None if not value else index.get(value,'unresolved')
        else:decoded[name]=value
    if all(f'position_{a}' in details for a in 'xyz'):
        decoded['position']=[struct.unpack('>f',struct.pack('>I',details[f'position_{a}']))[0] for a in 'xyz']
    if '__trigger_hits' in details:
        count,_=details.get('__trigger_count',(None,None))
        reason=details.get('__trigger_error')
        entries,reason=(None,reason) if reason else trigger_entries(details['__trigger_hits'],count)
        names=None
        if not reason:
            kept,rejected,unchecked=check_owners(entries,bodies or {},(slots or {}).get((t,slot),{}).get('packed_id'),name_offset)
            owners=dict(matched=len(kept)-unchecked,rejected=rejected,unchecked=unchecked)
            names,reason=objective_triggers(kept,bodies or {},name_offset)
        decoded['triggers']=names
        if reason:decoded['triggers_error']=reason
    if '__refs' in details:
        # The first word pointing at a vehicle or emplacement element names the turret's parent.
        parents=[r for r in details['__refs'] if r['family'] in PARENT_FAMILIES]
        decoded['parent']=None if not parents else dict(offset=parents[0]['offset'],
            **((slots or {}).get((parents[0]['family'],parents[0]['slot']))
               or dict(family=parents[0]['family'],slot=parents[0]['slot'],allocated=False)))
    if t in NET_INDEX_IS_SLOT:decoded['net_index']=slot
    decoded['authored_id']=None  # no authored u16 is kept in the element; see token for the authored identity
    h=details.get('handle')
    return decoded,(None if h is None else dict(index=h>>16,salt=h&0xffff)),owners


def _label_name(label):
    return re.sub(r'[^A-Za-z0-9._-]+','_',label).strip('_') or 'unlabelled'


def parse_row(label):
    """Structured row fields for a `<mode>/<map>/<profile_id>` label. Raises ValueError if it does not parse."""
    parts=label.split('/')
    if len(parts)!=3 or not all(parts):raise ValueError('label is not <mode>/<map>/<profile_id>')
    mode,map_name,profile=parts
    mode=MODE_ALIASES.get(mode,mode)
    if mode not in MODES:raise ValueError(f'unknown mode {mode!r}')
    if mode=='int':return _interdiction_row(map_name,profile)
    if mode=='esc':return _escalation_row(map_name,profile)
    map_name=MAP_ALIASES.get(map_name,map_name)
    if map_name in MAP_SHORT_NAMES:map_name=f'mag_{map_name}_final'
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
    return _row(mode,map_name,profile,attack,defend)


def _interdiction_row(map_name,profile):
    """Row fields for an `interdiction-<defender map>-<attacker>` profile on its own map."""
    if map_name in INTERDICTION_MAPS.values():map_name=f'mag_interdiction_{map_name}_final'
    if map_name not in INTERDICTION_MAPS:raise ValueError(f'unknown Interdiction map {map_name!r}')
    match=INTERDICTION_PROFILE.match(profile)
    if not match:raise ValueError(f'unknown profile id form {profile!r}')
    if match[1]!=INTERDICTION_MAPS[map_name]:raise ValueError('profile map differs from the label map')
    factions={name.lower():value for name,value in FACTIONS.items()}
    return _row('int',map_name,profile,factions[match[2]],factions[match[1]])


def _escalation_row(map_name,profile):
    """Row fields for an Escalation label: three factions by team slot, with no attacker or defender."""
    map_name=ESCALATION_MAPS.get(map_name,map_name)
    if map_name in ESCALATION_UNSERVED:raise ValueError(f'no known faction order for Escalation map {map_name!r}')
    if map_name not in ESCALATION_ROWS:raise ValueError(f'unknown Escalation map {map_name!r}')
    expected,factions=ESCALATION_ROWS[map_name]
    if profile!=expected:raise ValueError(f'unknown profile id {profile!r} for Escalation map {map_name!r}')
    return dict(mode='esc',mode_enum=MODES['esc'],map=map_name,profile_id=profile,
        canonical_label=f'esc/{map_name}/{profile}',factions=list(factions))


def _row(mode,map_name,profile,attack,defend):
    if attack==defend:raise ValueError('attacker and defender are the same faction')
    return dict(mode=mode,mode_enum=MODES[mode],map=map_name,profile_id=profile,
        canonical_label=f'{mode}/{map_name}/{profile}',
        attack_faction=attack,attack_faction_name=FACTION_NAMES[attack],
        defend_faction=defend,defend_faction_name=FACTION_NAMES[defend])


SOURCES={'automatic':'level','explicit':'replicated'}


def allocation(rows):
    """Allocation order evidence for one family's rows (in slot order)."""
    if any(r.get('id_kind')=='explicit' for r in rows):
        return dict(rule='slot named by the creator (untagged ObjectID type<<24|slot)',contiguous_from_zero=None,
                    order='creator_named_slots')
    slots=[r['slot'] for r in rows]
    contiguous=slots==list(range(len(slots)))
    return dict(rule=ALLOCATION_RULE,contiguous_from_zero=contiguous,
        order='ascending_slot' if contiguous else 'not_derivable_from_one_snapshot')


def _with_ordinals(t,rows,observations=None):
    contiguous=allocation(rows)['contiguous_from_zero']
    out=[]
    for i,r in enumerate(rows):
        row=dict(family=t,slot=r['slot'],packed_id=r['packed_id'],token=r['token'],
                 allocation_ordinal=i if contiguous else None,source=SOURCES[r['id_kind']])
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
            raw=sorted({n for o in seen for n in o['raw']})
            if raw:row['raw_fields']=[n[:-len('_handle')] if n.endswith('_handle') else n for n in raw]
            mismatches=[dict(file=o['file'],**m) for o in seen for m in o['raw_mismatch']]
            if mismatches:row['raw_mismatch']=mismatches
            rejected=[dict(file=o['file'],**x) for o in seen for x in o['trigger_rejected']]
            if rejected:row['trigger_rejected']=rejected
        out.append(row)
    return out


SETTLE_FAMILIES=(13,39,45,14)


def _settle_rows(fams):
    return {(t,r['slot'],r['token']) for t in SETTLE_FAMILIES if t in fams for r in fams[t][0]}


def find_superseded(loaded):
    """{path: later path} for settled snapshots that caught a pause in a map load.

    A settled snapshot is superseded when the next settled snapshot of the same engine process (same
    directory, next by sequence, same label) holds a strict superset of its objective, spawn, supply and
    emplacement rows; so are the timed snapshots taken between the two. A reload of the same map gives an
    equal set and keeps both."""
    by_dir={}
    for path,snap,_,fams in loaded:by_dir.setdefault(path.parent,[]).append((snap['sequence'],path,snap,fams))
    out={}
    for items in by_dir.values():
        items.sort(key=lambda item:item[0])
        settles=[item for item in items if item[2]['trigger']=='settled']
        for (seq,path,snap,fams),(later_seq,later,later_snap,later_fams) in zip(settles,settles[1:]):
            if snap.get('label')==later_snap.get('label') and _settle_rows(fams)<_settle_rows(later_fams):
                out[path]=later
                # Timed snapshots scheduled by the partial settle (before the next settle) go with it.
                for other_seq,other,other_snap,_ in items:
                    if seq<other_seq<later_seq and other_snap['trigger']=='timed':out[other]=later
    # A chain of partial snapshots points at the last of them.
    for path in list(out):
        while out[path] in out:out[path]=out[out[path]]
    return out


def normalise(paths,families=DEFAULT_FAMILIES,trigger='settled',expected=None,trigger_name_offset=None):
    """Returns {label: bindings document} for the snapshots at `paths`.

    `expected` is an optional {map: mag_v212_census_expected_tokens document}; its trigger tokens locate the
    trigger name word when `trigger_name_offset` is not given."""
    groups={}
    loaded=[(Path(p),)+load_snapshot(p) for p in sorted(Path(p) for p in paths)]
    superseded=find_superseded(loaded)
    # File names are prefixed with their directory when the inputs span more than one run directory.
    several=len({path.parent for path,*_ in loaded})>1
    name=lambda path:f'{path.parent.name}/{path.name}' if several else path.name
    dropped={}
    for path,snap,digest,fams in loaded:
        if trigger!='any' and snap['trigger']!=trigger:continue
        label=snap.get('label') or 'unlabelled'
        if path in superseded:
            dropped.setdefault(label,[]).append(dict(file=name(path),sequence=snap['sequence'],trigger=snap['trigger'],
                settle_allocated=len(_settle_rows(fams)),superseded_by=name(superseded[path])))
            continue
        # Timed snapshots are compared only with the same offset: one document per offset.
        offset=_uint(snap.get('offset_ms'),'timed offset_ms') if trigger=='timed' else None
        groups.setdefault((label,offset),[]).append((path,snap,digest,fams,handle_index(fams)))
    out={}
    for (label,offset),members in groups.items():
        doc=dict(format='mag_v212_pool_census_bindings',schema_version=1,label=label,
            source_image_sha256=ELF_SHA256,trigger=trigger,
            snapshots=[dict(file=name(p),sha256=d,sequence=s['sequence'],utc=s.get('utc'),trigger=s['trigger'],
                            **({'offset_ms':s['offset_ms']} if s.get('offset_ms') is not None else {}))
                       for p,s,d,_,_ in members],
            families={},consistent=True,excluded=[],superseded=dropped.get(label,[]),token_semantics=TOKEN_SEMANTICS)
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
        used={d['__trigger_count'][1] if '__trigger_count' in d else 'first_gap' for _,_,_,fams,_ in members
              for _,_,details in fams.values() for d in details.values()
              if '__trigger_hits' in d and '__trigger_error' not in d}
        # Trigger readings by their owner check; `unchecked` ones had no captured body and rest on the array alone.
        owner_check=dict(offset=TRIGGER_OWNER_OFFSET,matched=0,rejected=0,unchecked=0)
        doc['trigger_rule']=dict(array_offset=TRIGGER_ARRAY_OFFSET,order='array index',
            bounds=[b for b in TRIGGER_BOUNDS if b in used],owner_check=owner_check)
        selected=sorted(set(families) if families else {t for _,_,_,f,_ in members for t in f})
        for t in selected:
            variants=[]
            for (path,_,_,fams,index),bodies in zip(members,bodies_by_member):
                if t not in fams:continue
                rows,reason,details=fams[t]
                if reason:
                    doc['excluded'].append(dict(file=name(path),type=t,reason=reason));continue
                for v in variants:
                    if v['rows']==rows:v['snapshots'].append(name(path));break
                else:
                    v=dict(rows=rows,snapshots=[name(path)],observations={});variants.append(v)
                for slot,d in details.items():
                    if d:
                        decoded,handle,owners=observed(t,slot,d,index,bodies,name_offset,slot_index(fams))
                        v['observations'].setdefault(slot,[]).append(dict(file=name(path),decoded=decoded,handle=handle,
                            raw=d.get('__raw',[]),raw_mismatch=d.get('__raw_mismatch',[]),
                            trigger_rejected=owners['rejected'] if owners else []))
                        if owners:
                            for key in ('matched','unchecked'):owner_check[key]+=owners[key]
                            owner_check['rejected']+=len(owners['rejected'])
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
    loadable=[]
    for path in paths:
        try:loadable.append((Path(path),)+load_snapshot(path))
        except (OSError,ValueError):pass
    superseded=find_superseded(loadable)
    for path in paths:
        try:snap,_,fams=load_snapshot(path)
        except (OSError,ValueError) as error:
            lines.append(f'{path.name}: REJECTED {error}');continue
        counts=' '.join(f'{t}:{len(r)}' + ('!' if why else '') for t,(r,why,_) in sorted(fams.items()) if r or why)
        lines.append(f"{path.name}: label={snap.get('label')} trigger={snap['trigger']} "
                     f"integrity={snap.get('integrity')} errors={len(snap.get('errors',[]))} {counts}"
                     + (f' SUPERSEDED by {superseded[Path(path)].name}' if Path(path) in superseded else ''))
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
              f"consistent={doc['consistent']}{' inconsistent=' + ','.join(bad) if bad else ''} excluded={len(doc['excluded'])}"
              + (f" triggers_rejected={rejected}" if (rejected:=doc['trigger_rule']['owner_check']['rejected']) else ''))
    return 0


if __name__=='__main__':sys.exit(main())
