//! Retail 2.12 Main material texture sources (`material-textures.md`).
//!
//! [`read_retail_v212`] turns one item's sources ([`ItemSources`]), its item record and the Main
//! pass object into the item's texture sources: the ordinary bindings the material-binding child
//! makes, the producer-set bindings the flush run makes itself (units 12 and 14), and the
//! attribute-6 source. Every case the specification does not establish is an error, never a
//! guess.

use crate::guest::{GuestMemory, SourceError, be_u32, be_words};
use crate::material_sources::ItemSources;
use crate::scene_plan::{Attribute6Source, Selection};

/// Where the record table starts inside the primary material.
pub const RECORD_TABLE: usize = 0x60;
/// Bytes of one material texture record.
pub const RECORD_BYTES: usize = 32;
/// The material byte that holds the record count.
pub const RECORD_COUNT: usize = 0x55;
/// The producer-set units: the flush run binds them, the child never does.
pub const LIGHTING_UNIT: u32 = 12;
pub const ENVIRONMENT_UNIT: u32 = 14;
/// Retail 2.12: the pass word that names the default unit-14 compact descriptor.
pub const RETAIL_V212_DEFAULT_UNIT14: u32 = 0x1C4;
/// The texture-object offsets of the residency byte and the compact descriptor.
pub const OBJECT_RESIDENCY: u32 = 0x10;
pub const OBJECT_DESCRIPTOR: u32 = 0x30;
/// The residency byte of a resident object.
pub const RESIDENT: u8 = 2;

/// One texture-unit binding.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TextureBinding {
    pub unit: u32,
    pub selection: Selection,
    /// The guest address of the compact descriptor (its provenance).
    pub address: u32,
    pub descriptor: [u32; 8],
}

/// An item's texture sources.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MaterialTextures {
    /// Made by the material-binding child, in record order.
    pub ordinary: Vec<TextureBinding>,
    /// Made by the flush run for every item: unit 12 before unit 14.
    pub producer: Vec<TextureBinding>,
    pub attribute6: Attribute6Source,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum MaterialTextureError {
    /// The technique index is 32 or more.
    TechniqueIndex(u8),
    /// The record table runs past the material.
    RecordBounds {
        count: u8,
        material_bytes: usize,
    },
    /// A destination word outside the chunk.
    DestinationBounds {
        record: usize,
        offset: u32,
    },
    /// A destination word whose kind is not 0.
    DestinationKind {
        record: usize,
        word: u32,
    },
    /// A unit of 16 or more.
    Unit {
        record: usize,
        unit: u32,
    },
    /// A semantic code that disagrees with unit 12 or 14.
    SemanticCode {
        record: usize,
        code: u8,
        unit: u32,
    },
    /// Two selected records with one unit.
    DuplicateUnit(u32),
    /// A texture object address of zero or not 16-byte aligned.
    ObjectAddress {
        unit: u32,
        object: u32,
    },
    /// The object a binding needs is not resident.
    NotResident {
        unit: u32,
        object: u32,
        residency: u8,
    },
    /// Unit 12 or 14 is selected but the item names no lighting objects.
    NoLightingObjects {
        unit: u32,
    },
    /// The default unit-14 descriptor address is zero or misaligned.
    DefaultAddress(u32),
    Read(SourceError),
}

impl std::fmt::Display for MaterialTextureError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Read(error) => write!(f, "material textures: {error}"),
            other => write!(f, "material textures: {other:?}"),
        }
    }
}

impl std::error::Error for MaterialTextureError {}

fn read<M: GuestMemory + ?Sized>(
    memory: &M,
    address: u32,
    length: u32,
) -> Result<Vec<u8>, MaterialTextureError> {
    let short = |reason: String| {
        MaterialTextureError::Read(SourceError {
            address,
            length,
            reason,
        })
    };
    if u64::from(address) + u64::from(length) > 1 << 32 {
        return Err(short("range passes 2^32".into()));
    }
    let bytes = memory
        .read(address, length)
        .map_err(MaterialTextureError::Read)?;
    if bytes.len() != length as usize {
        return Err(short(format!("short read of {} bytes", bytes.len())));
    }
    Ok(bytes)
}

/// A resident texture object's binding at `unit`, or why it cannot be made.
fn object_binding<M: GuestMemory + ?Sized>(
    memory: &M,
    unit: u32,
    object: u32,
) -> Result<TextureBinding, MaterialTextureError> {
    let residency = object_residency(memory, unit, object)?;
    if residency != RESIDENT {
        return Err(MaterialTextureError::NotResident {
            unit,
            object,
            residency,
        });
    }
    let address = object.wrapping_add(OBJECT_DESCRIPTOR);
    let bytes = read(memory, address, 32)?;
    Ok(TextureBinding {
        unit,
        selection: Selection::ResidentObject,
        address,
        descriptor: be_words(&bytes, 0),
    })
}

fn object_residency<M: GuestMemory + ?Sized>(
    memory: &M,
    unit: u32,
    object: u32,
) -> Result<u8, MaterialTextureError> {
    if object == 0 || !object.is_multiple_of(16) {
        return Err(MaterialTextureError::ObjectAddress { unit, object });
    }
    Ok(read(memory, object.wrapping_add(OBJECT_RESIDENCY), 1)?[0])
}

/// The item's three lighting objects `A`, `B`, `C`, when `MBI+0x1B` bit 0 is set.
pub fn lighting_objects(mbi: &[u8; 32]) -> Option<[u32; 3]> {
    if mbi[0x1b] & 1 == 0 {
        return None;
    }
    let a = u32::from_be_bytes([mbi[9], mbi[10], mbi[11], mbi[12]]);
    Some([a, be_u32(mbi, 0x10), be_u32(mbi, 0x14)].map(|word| word & !0xf))
}

/// The texture sources of one retail 2.12 Main item (`material-textures.md`, "Behaviour").
pub fn read_retail_v212<M: GuestMemory + ?Sized>(
    memory: &M,
    source: &ItemSources,
    mbi: &[u8; 32],
    pass: u32,
) -> Result<MaterialTextures, MaterialTextureError> {
    use MaterialTextureError as E;
    let t = source.table_index;
    if t >= 32 {
        return Err(E::TechniqueIndex(t));
    }
    let material = &source.material;
    let count = *material.get(RECORD_COUNT).ok_or(E::RecordBounds {
        count: 0,
        material_bytes: material.len(),
    })?;
    if RECORD_TABLE + RECORD_BYTES * count as usize > material.len() {
        return Err(E::RecordBounds {
            count,
            material_bytes: material.len(),
        });
    }

    // Rules 1–3: the selected records, their units and which of them are producer-set.
    let mut selected: Vec<(usize, u32, u32)> = Vec::new(); // (record, unit, object)
    for record in 0..count as usize {
        let at = RECORD_TABLE + RECORD_BYTES * record;
        if be_u32(material, at + 8) >> t & 1 == 0 {
            continue;
        }
        let object = be_u32(material, at + 4);
        let code = material[at + 12];
        let offset = be_u32(material, at + 16);
        if u64::from(offset) + 4 > source.chunk.len() as u64 {
            return Err(E::DestinationBounds { record, offset });
        }
        let word = be_u32(&source.chunk, offset as usize);
        if (word >> 24) & 0xf != 0 {
            return Err(E::DestinationKind { record, word });
        }
        let unit = (word >> 14) & 0x3ff;
        if unit >= 16 {
            return Err(E::Unit { record, unit });
        }
        if (code == 0) != (unit == LIGHTING_UNIT) || (code == 2) != (unit == ENVIRONMENT_UNIT) {
            return Err(E::SemanticCode { record, code, unit });
        }
        if selected.iter().any(|&(_, u, _)| u == unit) {
            return Err(E::DuplicateUnit(unit));
        }
        selected.push((record, unit, object));
    }

    // Rule 4: ordinary bindings, in record order.
    let producer_unit = |unit: u32| unit == LIGHTING_UNIT || unit == ENVIRONMENT_UNIT;
    let ordinary = selected
        .iter()
        .filter(|&&(_, unit, _)| !producer_unit(unit))
        .map(|&(_, unit, object)| object_binding(memory, unit, object))
        .collect::<Result<Vec<_>, _>>()?;

    // Rule 5: producer bindings.
    let has = |unit: u32| selected.iter().any(|&(_, u, _)| u == unit);
    let mut producer = Vec::new();
    if has(LIGHTING_UNIT) || has(ENVIRONMENT_UNIT) {
        let first = if has(LIGHTING_UNIT) {
            LIGHTING_UNIT
        } else {
            ENVIRONMENT_UNIT
        };
        let [a, b, c] = lighting_objects(mbi).ok_or(E::NoLightingObjects { unit: first })?;
        if has(LIGHTING_UNIT) {
            let mut chosen = None;
            for object in [a, b, c] {
                if object_residency(memory, LIGHTING_UNIT, object)? == RESIDENT {
                    chosen = Some(object);
                    break;
                }
            }
            // None resident: report the last candidate's state.
            let object = chosen.unwrap_or(c);
            producer.push(object_binding(memory, LIGHTING_UNIT, object)?);
        }
        if has(ENVIRONMENT_UNIT) {
            producer.push(object_binding(memory, ENVIRONMENT_UNIT, c)?);
        }
    } else {
        let field = read(memory, pass.wrapping_add(RETAIL_V212_DEFAULT_UNIT14), 4)?;
        let address = be_u32(&field, 0);
        if address == 0 || !address.is_multiple_of(4) {
            return Err(E::DefaultAddress(address));
        }
        let bytes = read(memory, address, 32)?;
        producer.push(TextureBinding {
            unit: ENVIRONMENT_UNIT,
            selection: Selection::ResidentObject,
            address,
            descriptor: be_words(&bytes, 0),
        });
    }

    // Rule 6: no item-level attribute-6 value.
    Ok(MaterialTextures {
        ordinary,
        producer,
        attribute6: Attribute6Source::None,
    })
}

#[cfg(test)]
mod tests {
    //! The synthetic vectors of `material-textures.md`.
    use super::*;
    use crate::guest::SparseMemory;
    use crate::material_sources::{GeometrySource, MESH_BYTES};

    const MATERIAL: u32 = 0x0100_0000;
    const CHUNK: u32 = 0x0400_0000;
    const PASS: u32 = 0x0600_0000;
    const DEFAULT: u32 = 0x0500_0000;
    const A: u32 = 0x0300_0000;
    const B: u32 = 0x0300_0100;
    const C: u32 = 0x0300_0200;

    fn descriptor(object: u32) -> [u32; 8] {
        [
            object,
            0x0001_8629,
            0x0003_0121,
            0x8007_8020,
            0x0000_AAE4,
            0x0206_2000,
            0x0100_0100,
            0x0010_0000,
        ]
    }

    struct Case {
        memory: SparseMemory,
        source: ItemSources,
        mbi: [u8; 32],
    }

    impl Case {
        /// The common setup: three records, `t = 1`, lighting objects named, all resident.
        fn new() -> Self {
            let mut material = vec![0u8; 0x100];
            material[RECORD_COUNT] = 3;
            let mut chunk = vec![0u8; 0x80];
            let records: [(u32, u32, u8, u32, u32); 3] = [
                (0x0200_0000, 0x2, 3, 0x40, 0x6000_4012),
                (0x0200_0100, 0x1, 4, 0x44, 0x6000_0012),
                (0x0200_0200, 0x2, 2, 0x48, 0x6003_8012),
            ];
            let mut memory = SparseMemory::new();
            for (index, &(object, mask, code, offset, word)) in records.iter().enumerate() {
                let at = RECORD_TABLE + RECORD_BYTES * index;
                material[at + 4..at + 8].copy_from_slice(&object.to_be_bytes());
                material[at + 8..at + 12].copy_from_slice(&mask.to_be_bytes());
                material[at + 12] = code;
                material[at + 13] = 1;
                material[at + 16..at + 20].copy_from_slice(&offset.to_be_bytes());
                chunk[offset as usize..offset as usize + 4].copy_from_slice(&word.to_be_bytes());
                put_object(&mut memory, object, RESIDENT);
            }
            for object in [A, B, C] {
                put_object(&mut memory, object, RESIDENT);
            }
            memory.put_u32(PASS + RETAIL_V212_DEFAULT_UNIT14, DEFAULT);
            memory.put_words(DEFAULT, &descriptor(DEFAULT));
            let mut mbi = [0u8; 32];
            mbi[0x1b] = 1;
            mbi[9..13].copy_from_slice(&(A | 1).to_be_bytes());
            mbi[0x10..0x14].copy_from_slice(&(B | 8).to_be_bytes());
            mbi[0x14..0x18].copy_from_slice(&(C | 8).to_be_bytes());
            let source = ItemSources {
                mesh_address: 0x0700_0000,
                mesh: [0; MESH_BYTES],
                mesh_group: 5,
                material_address: MATERIAL,
                material,
                selector: 0,
                table_index: 1,
                chunk_address: CHUNK,
                chunk,
                microcode_address: 0,
                microcode: Vec::new(),
                flags: 0,
                alpha: 0,
                geometry: GeometrySource::Static { first: 0 },
                recorded_partitions: 1,
            };
            Self {
                memory,
                source,
                mbi,
            }
        }

        fn record(&mut self, index: usize, field: usize, value: u32) {
            let at = RECORD_TABLE + RECORD_BYTES * index + field;
            self.source.material[at..at + 4].copy_from_slice(&value.to_be_bytes());
        }

        fn code(&mut self, index: usize, code: u8) {
            self.source.material[RECORD_TABLE + RECORD_BYTES * index + 12] = code;
        }

        fn word(&mut self, offset: usize, word: u32) {
            self.source.chunk[offset..offset + 4].copy_from_slice(&word.to_be_bytes());
        }

        fn run(&self) -> Result<MaterialTextures, MaterialTextureError> {
            read_retail_v212(&self.memory, &self.source, &self.mbi, PASS)
        }
    }

    fn put_object(memory: &mut SparseMemory, object: u32, residency: u8) {
        memory.put(object, &[0u8; 0x50]);
        memory.put(object + OBJECT_RESIDENCY, &[residency]);
        memory.put_words(object + OBJECT_DESCRIPTOR, &descriptor(object));
    }

    fn binding(unit: u32, object: u32) -> TextureBinding {
        TextureBinding {
            unit,
            selection: Selection::ResidentObject,
            address: object + OBJECT_DESCRIPTOR,
            descriptor: descriptor(object),
        }
    }

    #[test]
    fn base_case() {
        let out = Case::new().run().unwrap();
        assert_eq!(out.ordinary, vec![binding(1, 0x0200_0000)]);
        assert_eq!(out.producer, vec![binding(14, C)]);
        assert_eq!(out.attribute6, Attribute6Source::None);
    }

    #[test]
    fn no_producer_unit_binds_the_pass_default() {
        let mut case = Case::new();
        case.record(2, 8, 0x1);
        // The default does not need the lighting objects.
        case.mbi[0x1b] = 0;
        let out = case.run().unwrap();
        assert_eq!(out.ordinary, vec![binding(1, 0x0200_0000)]);
        assert_eq!(
            out.producer,
            vec![TextureBinding {
                unit: 14,
                selection: Selection::ResidentObject,
                address: DEFAULT,
                descriptor: descriptor(DEFAULT),
            }]
        );
    }

    #[test]
    fn default_address_must_be_valid() {
        let mut case = Case::new();
        case.record(2, 8, 0x1);
        case.memory.put_u32(PASS + RETAIL_V212_DEFAULT_UNIT14, 0);
        assert_eq!(case.run(), Err(MaterialTextureError::DefaultAddress(0)));
    }

    #[test]
    fn unit_twelve_takes_the_first_resident_object() {
        let mut case = Case::new();
        case.word(0x48, 0x6003_0012);
        case.code(2, 0);
        put_object(&mut case.memory, A, 1);
        put_object(&mut case.memory, B, 1);
        let out = case.run().unwrap();
        assert_eq!(out.producer, vec![binding(12, C)]);

        let mut case = Case::new();
        case.word(0x48, 0x6003_0012);
        case.code(2, 0);
        assert_eq!(case.run().unwrap().producer, vec![binding(12, A)]);
    }

    #[test]
    fn units_twelve_and_fourteen_together() {
        let mut case = Case::new();
        // Record 1 becomes a unit-12 record of technique 1.
        case.record(1, 8, 0x2);
        case.code(1, 0);
        case.word(0x44, 0x6003_0012);
        let out = case.run().unwrap();
        assert_eq!(out.producer, vec![binding(12, A), binding(14, C)]);
    }

    #[test]
    fn non_resident_objects_decline() {
        let mut case = Case::new();
        put_object(&mut case.memory, 0x0200_0000, 1);
        assert_eq!(
            case.run(),
            Err(MaterialTextureError::NotResident {
                unit: 1,
                object: 0x0200_0000,
                residency: 1
            })
        );
        let mut case = Case::new();
        put_object(&mut case.memory, C, 1);
        assert!(matches!(
            case.run(),
            Err(MaterialTextureError::NotResident { unit: 14, .. })
        ));
        let mut case = Case::new();
        case.word(0x48, 0x6003_0012);
        case.code(2, 0);
        for object in [A, B, C] {
            put_object(&mut case.memory, object, 1);
        }
        assert!(matches!(
            case.run(),
            Err(MaterialTextureError::NotResident { unit: 12, .. })
        ));
    }

    #[test]
    fn lighting_objects_must_be_named() {
        let mut case = Case::new();
        case.mbi[0x1b] = 0;
        assert_eq!(
            case.run(),
            Err(MaterialTextureError::NoLightingObjects { unit: 14 })
        );
    }

    #[test]
    fn semantic_code_must_agree() {
        let mut case = Case::new();
        case.code(2, 3);
        assert!(matches!(
            case.run(),
            Err(MaterialTextureError::SemanticCode { record: 2, .. })
        ));
        let mut case = Case::new();
        case.code(0, 2);
        assert!(matches!(
            case.run(),
            Err(MaterialTextureError::SemanticCode { record: 0, .. })
        ));
    }

    #[test]
    fn destination_word_checks() {
        let mut case = Case::new();
        case.word(0x40, 0x6100_4012);
        assert!(matches!(
            case.run(),
            Err(MaterialTextureError::DestinationKind { record: 0, .. })
        ));
        let mut case = Case::new();
        case.record(0, 16, 0x80);
        assert_eq!(
            case.run(),
            Err(MaterialTextureError::DestinationBounds {
                record: 0,
                offset: 0x80
            })
        );
        let mut case = Case::new();
        case.word(0x40, 0x6004_0012);
        assert_eq!(
            case.run(),
            Err(MaterialTextureError::Unit {
                record: 0,
                unit: 16
            })
        );
    }

    #[test]
    fn duplicate_units_decline() {
        let mut case = Case::new();
        case.word(0x48, 0x6000_4012);
        case.code(2, 3);
        assert_eq!(case.run(), Err(MaterialTextureError::DuplicateUnit(1)));
    }

    #[test]
    fn table_bounds_and_technique_index() {
        let mut case = Case::new();
        case.source.material[RECORD_COUNT] = 7;
        assert!(matches!(
            case.run(),
            Err(MaterialTextureError::RecordBounds { count: 7, .. })
        ));
        let mut case = Case::new();
        case.source.table_index = 32;
        assert_eq!(case.run(), Err(MaterialTextureError::TechniqueIndex(32)));
    }

    #[test]
    fn misaligned_objects_decline() {
        let mut case = Case::new();
        case.record(0, 4, 0x0200_0008);
        assert_eq!(
            case.run(),
            Err(MaterialTextureError::ObjectAddress {
                unit: 1,
                object: 0x0200_0008
            })
        );
    }

    #[test]
    fn ordinary_bindings_keep_record_order() {
        let mut case = Case::new();
        // Record 1 joins technique 1 at unit 0, after record 0's unit 1.
        case.record(1, 8, 0x2);
        let out = case.run().unwrap();
        assert_eq!(
            out.ordinary,
            vec![binding(1, 0x0200_0000), binding(0, 0x0200_0100)]
        );
    }

    #[test]
    fn lighting_object_words_drop_their_flags() {
        let case = Case::new();
        assert_eq!(lighting_objects(&case.mbi), Some([A, B, C]));
    }
}
