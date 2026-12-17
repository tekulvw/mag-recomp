//! Fog's prepared rows recovered from the retail 2.12 group-13 setup bank, and the checks of the
//! computed fog values against it (`main-fog-values.md`, "Prepared rows on retail 2.12").

use crate::fog_values::{FogValues, PreparedFogRows};
use crate::program_compilation::{CompileError, InlineLayout, inline_layout, relocation_map};
use crate::setup::OwnedSetupBank;
use std::collections::BTreeMap;

/// The 3-D object's subchannel and the methods read from it.
const THREE_D: u32 = 0;
const CONSTANT_LOAD: u32 = 0x1efc;
const CONSTANT_FIRST: u32 = 0x1f00;
const CONSTANT_LAST: u32 = 0x1f7c;
const SHADER_PROGRAM: u32 = 0x08e4;
const BOUNDS_MIN: u32 = 0x0384;
const BOUNDS_MAX: u32 = 0x0388;
/// The 2-D surface object's subchannel and methods.
const SURFACE_2D: u32 = 3;
const DESTINATION_DMA: u32 = 0x0188;
const COLOUR_FORMAT: u32 = 0x0300;
const PITCHES: u32 = 0x0304;
const DESTINATION_OFFSET: u32 = 0x030c;
/// The CPU image transfer object's subchannel and methods.
const IMAGE: u32 = 5;
const POINT: u32 = 0x0304;
const SIZE_OUT: u32 = 0x0308;
const SIZE_IN: u32 = 0x030c;
const TEXELS: u32 = 0x0400;
const TEXELS_LAST: u32 = 0x1ffc;
/// 32-bit texels.
const FORMAT_Y32: u32 = 0xb;
const DMA_LOCAL: u32 = 0xfeed_0000;
const DMA_MAIN: u32 = 0xfeed_0001;

/// Why the rows could not be recovered, or the values disagree with the bank.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FogBankError {
    /// The bank writes no fragment program, or several.
    Program,
    /// A constant write outside a load packet.
    ConstantWrite,
    /// The bank does not load vertex row 0 or 1 completely.
    VertexRow(u32),
    /// A CPU image transfer the recovery does not understand: its state, size or destination.
    Transfer(&'static str),
    /// A transfer's destination is not the start of an inline constant row.
    NotARow(usize),
    /// A slot maps to rows written with different values, or to written and unwritten rows.
    Slot(u32),
    /// Slot 0 or 2, whose lanes the values read, has no bank row.
    Missing(u32),
    /// Neither fog fragment program is present.
    NoProgram,
    /// The chosen program's microcode or directory could not be read.
    Microcode(CompileError),
    /// The recovered tint selects a variant that selects the other.
    Variant,
    /// A computed fragment row differs from the bank's.
    Row(u32),
    /// The bank writes no depth-bounds range.
    NoBounds,
    /// The computed depth-bounds range differs from the bank's.
    Bounds,
}

/// One fog fragment program variant: its microcode and its file's relocation directory.
#[derive(Clone, Copy, Debug)]
pub struct FogProgram<'a> {
    pub microcode: &'a [u8],
    pub directory: &'a [u8],
}

/// What the bank holds for the fog producer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct BankFogRows {
    pub prepared: PreparedFogRows,
    /// The variant the rows were recovered with: `true` for the tinted program.
    pub tinted: bool,
    /// The bank row of each logical slot the chosen program's directory maps and the bank wrote.
    pub fragment: BTreeMap<u32, [u32; 4]>,
    /// The last depth-bounds range the bank writes, as bit patterns.
    pub bounds: Option<[u32; 2]>,
}

/// The 2-D surface and image transfer state a transfer is read with: destination context and
/// offset, pitches, point and output size.
type TransferState = (
    Option<u32>,
    Option<u32>,
    Option<u32>,
    Option<u32>,
    Option<u32>,
);
/// The bank rows by logical slot, and `R0`–`R4`.
type SlotRows = (BTreeMap<u32, [u32; 4]>, [[u32; 4]; 5]);

/// Everything read from the bank before a variant is chosen.
struct BankContents {
    vertex: BTreeMap<u32, [Option<u32>; 4]>,
    /// (byte offset into the program copy, half-exchanged row).
    rows: Vec<(usize, [u32; 4])>,
    bounds: [Option<u32>; 2],
}

fn read_bank(bank: &OwnedSetupBank, microcode_bytes: usize) -> Result<BankContents, FogBankError> {
    let mut vertex: BTreeMap<u32, [Option<u32>; 4]> = BTreeMap::new();
    let mut bounds = [None; 2];
    let mut program: Option<u32> = None;
    // Packet ordinal and the load row it began with.
    let mut load: Option<(u32, u32)> = None;
    // The 2-D surface state and the transfer in progress.
    let mut destination_dma = None;
    let mut format = None;
    let mut pitch = None;
    let mut destination = None;
    let mut point = None;
    let mut size_out = None;
    let mut size_in = None;
    // (destination location, byte address, texel words) of each transfer.
    let mut transfers: Vec<(u32, u64, Vec<u32>)> = Vec::new();
    let mut texels: Option<(u32, Vec<u32>)> = None;
    let flush = |texels: &mut Option<(u32, Vec<u32>)>,
                 transfers: &mut Vec<(u32, u64, Vec<u32>)>,
                 state: TransferState|
     -> Result<(), FogBankError> {
        let Some((_, words)) = texels.take() else {
            return Ok(());
        };
        let (dma, offset, pitch, point, size) = state;
        let dma = dma.ok_or(FogBankError::Transfer("destination context"))?;
        let offset = offset.ok_or(FogBankError::Transfer("destination offset"))?;
        let pitch = pitch.ok_or(FogBankError::Transfer("pitch"))? >> 16;
        let point = point.ok_or(FogBankError::Transfer("point"))?;
        let size = size.ok_or(FogBankError::Transfer("size"))?;
        let (width, height) = (size & 0xffff, size >> 16);
        if width as usize * height as usize != words.len() || height != 1 {
            return Err(FogBankError::Transfer("size"));
        }
        let (x, y) = (point & 0xffff, point >> 16);
        let address = offset as u64 + y as u64 * pitch as u64 + 4 * x as u64;
        transfers.push((dma, address, words));
        Ok(())
    };
    for write in &bank.methods {
        let state = (destination_dma, destination, pitch, point, size_out);
        match (write.subchannel, write.method) {
            (THREE_D, CONSTANT_LOAD) => load = Some((write.packet, write.value)),
            (THREE_D, CONSTANT_FIRST..=CONSTANT_LAST) => {
                let Some((_, row)) = load.filter(|(packet, _)| *packet == write.packet) else {
                    return Err(FogBankError::ConstantWrite);
                };
                let k = (write.method - CONSTANT_FIRST) / 4;
                let lanes = vertex.entry(row + k / 4).or_default();
                lanes[(k % 4) as usize] = Some(write.value);
            }
            (THREE_D, SHADER_PROGRAM) => match program {
                Some(value) if value != write.value => return Err(FogBankError::Program),
                _ => program = Some(write.value),
            },
            (THREE_D, BOUNDS_MIN) => bounds[0] = Some(write.value),
            (THREE_D, BOUNDS_MAX) => bounds[1] = Some(write.value),
            (SURFACE_2D, method) => {
                flush(&mut texels, &mut transfers, state)?;
                match method {
                    DESTINATION_DMA => destination_dma = Some(write.value),
                    COLOUR_FORMAT => format = Some(write.value),
                    PITCHES => pitch = Some(write.value),
                    DESTINATION_OFFSET => destination = Some(write.value),
                    _ => {}
                }
            }
            (IMAGE, TEXELS..=TEXELS_LAST) => {
                if format != Some(FORMAT_Y32) {
                    return Err(FogBankError::Transfer("colour format"));
                }
                if size_in != size_out {
                    return Err(FogBankError::Transfer("size"));
                }
                match &mut texels {
                    Some((packet, words)) if *packet == write.packet => words.push(write.value),
                    _ => {
                        flush(&mut texels, &mut transfers, state)?;
                        texels = Some((write.packet, vec![write.value]));
                    }
                }
            }
            (IMAGE, method) => {
                flush(&mut texels, &mut transfers, state)?;
                match method {
                    POINT => point = Some(write.value),
                    SIZE_OUT => size_out = Some(write.value),
                    SIZE_IN => size_in = Some(write.value),
                    _ => {}
                }
            }
            _ => {}
        }
    }
    flush(
        &mut texels,
        &mut transfers,
        (destination_dma, destination, pitch, point, size_out),
    )?;

    let program = program.ok_or(FogBankError::Program)?;
    let program_dma = match program & 3 {
        1 => DMA_LOCAL,
        2 => DMA_MAIN,
        _ => return Err(FogBankError::Program),
    };
    let start = u64::from(program & !3);
    let mut rows = Vec::with_capacity(transfers.len());
    for (dma, address, words) in transfers {
        if dma != program_dma {
            return Err(FogBankError::Transfer("destination context"));
        }
        let offset = address
            .checked_sub(start)
            .filter(|o| o + 16 <= microcode_bytes as u64)
            .ok_or(FogBankError::Transfer(
                "destination outside the fog program",
            ))?;
        let row: [u32; 4] = words
            .iter()
            .map(|w| w.rotate_left(16))
            .collect::<Vec<_>>()
            .try_into()
            .map_err(|_| FogBankError::Transfer("size"))?;
        rows.push((offset as usize, row));
    }
    Ok(BankContents {
        vertex,
        rows,
        bounds,
    })
}

/// The bank rows of the slots `program`'s directory maps (`main-fog-values.md`, "Recovery",
/// step 3), with the slots 0–4 as `R0`–`R4`.
fn bank_rows(contents: &BankContents, program: &FogProgram<'_>) -> Result<SlotRows, FogBankError> {
    let layout: InlineLayout = inline_layout(program.microcode).map_err(FogBankError::Microcode)?;
    let mut written: BTreeMap<usize, [u32; 4]> = BTreeMap::new();
    for (offset, row) in &contents.rows {
        let index = layout
            .rows
            .iter()
            .position(|(at, _)| at == offset)
            .ok_or(FogBankError::NotARow(*offset))?;
        // A later transfer to the same row wins, as the RSX would read it.
        written.insert(index, *row);
    }
    // Every slot the directory can name: rows 0–7 of the values.
    let map = relocation_map(program.directory, &layout, 8).map_err(FogBankError::Microcode)?;
    let mut slots = BTreeMap::new();
    for (slot, inline_rows) in map.iter().enumerate() {
        let values: Vec<Option<&[u32; 4]>> = inline_rows.iter().map(|r| written.get(r)).collect();
        match values.first() {
            None => {}
            Some(None) if values.iter().all(Option::is_none) => {}
            Some(Some(first)) if values.iter().all(|v| *v == Some(first)) => {
                slots.insert(slot as u32, **first);
            }
            _ => return Err(FogBankError::Slot(slot as u32)),
        }
    }
    let mut prepared = [[0u32; 4]; 5];
    for (slot, row) in prepared.iter_mut().enumerate() {
        match slots.get(&(slot as u32)) {
            Some(value) => *row = *value,
            None if slot == 0 || slot == 2 => return Err(FogBankError::Missing(slot as u32)),
            None => {}
        }
    }
    Ok((slots, prepared))
}

/// Recovers the prepared rows from the group-13 bank. `programs` are the untinted (registry
/// index 3) and tinted (4) fog fragment programs; `z0` is the `Z0` constant's bits.
pub fn recover_fog_rows(
    bank: &OwnedSetupBank,
    programs: [Option<FogProgram<'_>>; 2],
    z0: u32,
) -> Result<BankFogRows, FogBankError> {
    let first = match programs {
        [Some(_), _] => false,
        [None, Some(_)] => true,
        [None, None] => return Err(FogBankError::NoProgram),
    };
    let largest = programs
        .iter()
        .flatten()
        .map(|p| p.microcode.len())
        .max()
        .unwrap_or(0);
    let contents = read_bank(bank, largest)?;
    let selects = |rows: &[[u32; 4]; 5]| f32::from_bits(rows[0][3]) > f32::from_bits(z0);
    let mut tinted = first;
    let program = programs[usize::from(tinted)].expect("the chosen program is present");
    let (mut slots, mut prepared) = bank_rows(&contents, &program)?;
    if selects(&prepared) != tinted
        && let Some(other) = programs[usize::from(!tinted)]
    {
        tinted = !tinted;
        (slots, prepared) = bank_rows(&contents, &other)?;
        if selects(&prepared) != tinted {
            return Err(FogBankError::Variant);
        }
    }
    let row = |r: u32| -> Result<[u32; 4], FogBankError> {
        let lanes = contents.vertex.get(&r).ok_or(FogBankError::VertexRow(r))?;
        let mut out = [0u32; 4];
        for (lane, value) in lanes.iter().enumerate() {
            out[lane] = value.ok_or(FogBankError::VertexRow(r))?;
        }
        Ok(out)
    };
    Ok(BankFogRows {
        prepared: PreparedFogRows {
            vertex: [row(0)?, row(1)?],
            fragment: prepared,
        },
        tinted,
        fragment: slots,
        bounds: match contents.bounds {
            [Some(min), Some(max)] => Some([min, max]),
            _ => None,
        },
    })
}

/// The checks of the computed values against the bank (`main-fog-values.md`, "Checks against
/// the bank").
pub fn check_against_bank(values: &FogValues, bank: &BankFogRows) -> Result<(), FogBankError> {
    for (n, row) in values.fragment_rows.iter().enumerate().skip(5) {
        let Some(written) = bank.fragment.get(&(n as u32)) else {
            continue;
        };
        let agrees = (0..4).all(|lane| {
            if n == 5 && lane == 2 {
                let (a, b) = (f32::from_bits(row[lane]), f32::from_bits(written[lane]));
                a == b || (a.is_finite() && b.is_finite() && row[lane].abs_diff(written[lane]) <= 1)
            } else {
                row[lane] == written[lane]
            }
        });
        if !agrees {
            return Err(FogBankError::Row(n as u32));
        }
    }
    let [min, max] = bank.bounds.ok_or(FogBankError::NoBounds)?;
    let lower = f64::from(f32::from_bits(values.bounds[0]));
    if (lower - f64::from(f32::from_bits(min))).abs() > 2f64.powi(-22) || max != values.bounds[1] {
        return Err(FogBankError::Bounds);
    }
    Ok(())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::guest::SparseMemory;
    use crate::setup::copy_setup_bank;

    fn exchanged(words: &[u32]) -> Vec<u8> {
        words
            .iter()
            .flat_map(|w| w.rotate_left(16).to_be_bytes())
            .collect()
    }

    /// A fragment program with seven instructions, each followed by one inline row (14 rows of
    /// 16 bytes), and a directory mapping slot `s` to the inline row after instruction `s`.
    pub(crate) fn program(slots: &[&[u16]]) -> (Vec<u8>, Vec<u8>) {
        let mut words = Vec::new();
        for n in 0..7u32 {
            words.extend([
                (2 << 24) | (15 << 9) | u32::from(n == 6),
                0x1c800 | (7 << 18),
                2 | 0x1c800,
                0x1c800,
            ]);
            words.extend([0, 0, 0, 0]);
        }
        let microcode = exchanged(&words);
        let mut directory = vec![0u8; 24 + 4 * 8];
        for slot in 0..8 {
            let list = directory.len();
            let entries: &[u16] = slots.get(slot).copied().unwrap_or(&[]);
            directory[24 + 4 * slot..28 + 4 * slot].copy_from_slice(&(list as u32).to_be_bytes());
            directory.extend((entries.len() as u16).to_be_bytes());
            for e in entries {
                directory.extend(e.to_be_bytes());
            }
        }
        (microcode, directory)
    }

    /// The default directory: slot `s` → the inline row after instruction `s` (16-byte unit
    /// `2s + 1`).
    pub(crate) const SLOTS: [&[u16]; 7] = [&[1], &[3], &[5], &[7], &[9], &[11], &[13]];

    pub(crate) const PROGRAM: u32 = 0x0008_0000;

    fn header(subchannel: u32, method: u32, count: u32) -> u32 {
        (count << 18) | (subchannel << 13) | method
    }

    /// A group-13 bank: the static load of row `0x1D3`, rows 1 and 0, the program, one 16-byte
    /// transfer per `(unit, row)`, the bounds, then return.
    pub(crate) fn bank_words(
        vertex: [[u32; 4]; 2],
        rows: &[(u32, [u32; 4])],
        bounds: Option<[u32; 2]>,
    ) -> Vec<u32> {
        let mut w = vec![header(0, CONSTANT_LOAD, 5), 0x1d3, 0, 0, 0, 0];
        w.extend([header(0, CONSTANT_LOAD, 5), 1]);
        w.extend(vertex[1]);
        w.extend([header(0, CONSTANT_LOAD, 5), 0]);
        w.extend(vertex[0]);
        w.extend([header(0, SHADER_PROGRAM, 1), PROGRAM | 1]);
        for (unit, row) in rows {
            w.extend([header(3, 0x184, 2), DMA_LOCAL, DMA_LOCAL]);
            w.extend([header(3, DESTINATION_OFFSET, 1), PROGRAM]);
            w.extend([header(3, COLOUR_FORMAT, 2), FORMAT_Y32, 0x1000_1000]);
            w.extend([header(5, POINT, 3), 4 * unit, 0x0001_0004, 0x0001_0004]);
            w.push(header(5, TEXELS, 4));
            w.extend(row.iter().map(|v| v.rotate_left(16)));
        }
        w.extend([header(0, SHADER_PROGRAM, 1), PROGRAM | 1]);
        if let Some([min, max]) = bounds {
            w.extend([header(0, 0x380, 3), 1, min, max]);
        }
        w.push(0x0002_0000);
        w
    }

    pub(crate) fn copied(words: &[u32]) -> OwnedSetupBank {
        let mut memory = SparseMemory::new();
        let bytes: Vec<u8> = words.iter().flat_map(|w| w.to_be_bytes()).collect();
        memory.put(0x0010_0000, &bytes);
        copy_setup_bank(&memory, 0x0010_0000, 8192, 32).unwrap()
    }

    fn row(n: u32) -> [u32; 4] {
        [n, n + 1, n + 2, (n as f32 + 0.5).to_bits()]
    }

    /// B1's rows: slot `s` → `row(10 s)`, untinted (`R0.w = -0.04`).
    fn b1_rows() -> Vec<(u32, [u32; 4])> {
        (0..7)
            .map(|s| {
                let mut value = row(10 * s);
                if s == 0 {
                    value[3] = (-0.04f32).to_bits();
                }
                (2 * s + 1, value)
            })
            .collect()
    }

    const VERTEX: [[u32; 4]; 2] = [[1, 2, 3, 4], [5, 6, 7, 8]];

    #[test]
    fn b1_recovers_the_rows() {
        let (microcode, directory) = program(&SLOTS);
        let fog = FogProgram {
            microcode: &microcode,
            directory: &directory,
        };
        let bank = copied(&bank_words(
            VERTEX,
            &b1_rows(),
            Some([0x3f40_0000, 0x3f80_0000]),
        ));
        let out = recover_fog_rows(&bank, [Some(fog), Some(fog)], 0).unwrap();
        assert!(!out.tinted);
        assert_eq!(out.prepared.vertex, VERTEX);
        for s in 0..5 {
            assert_eq!(out.prepared.fragment[s], b1_rows()[s].1, "slot {s}");
        }
        assert_eq!(out.fragment.len(), 7);
        assert_eq!(out.bounds, Some([0x3f40_0000, 0x3f80_0000]));
    }

    #[test]
    fn b2_to_b4_decline() {
        let (microcode, directory) = program(&SLOTS);
        let plain = FogProgram {
            microcode: &microcode,
            directory: &directory,
        };
        let recover = |words: &[u32], fog: FogProgram<'_>| {
            recover_fog_rows(&copied(words), [Some(fog), None], 0)
        };
        // B2: slot 3 mapped to two rows written with different values.
        let (_, two) = program(&[&[1], &[3], &[5], &[7, 9], &[9], &[11], &[13]]);
        let doubled = FogProgram {
            microcode: &microcode,
            directory: &two,
        };
        let mut rows = b1_rows();
        rows[4].1[0] ^= 1;
        assert_eq!(
            recover(&bank_words(VERTEX, &rows, None), doubled),
            Err(FogBankError::Slot(3))
        );
        // B3: no load of vertex row 1.
        let mut words = bank_words(VERTEX, &b1_rows(), None);
        words.drain(6..12);
        assert_eq!(recover(&words, plain), Err(FogBankError::VertexRow(1)));
        // B4: a transfer 8 bytes past a row's start (unit 5, x = 20 texels → 22).
        let mut words = bank_words(VERTEX, &b1_rows(), None);
        let at = words.iter().position(|w| *w == 20).unwrap();
        words[at] = 22;
        assert_eq!(
            recover(&words, plain),
            Err(FogBankError::NotARow(5 * 16 + 8))
        );
        // Slot 0 without a row in the bank.
        let rows: Vec<_> = b1_rows().into_iter().skip(1).collect();
        assert_eq!(
            recover(&bank_words(VERTEX, &rows, None), plain),
            Err(FogBankError::Missing(0))
        );
        // A transfer outside the program copy.
        let mut words = bank_words(VERTEX, &b1_rows(), None);
        let at = words.iter().position(|w| *w == PROGRAM).unwrap();
        words[at] = PROGRAM + 0x1000;
        assert!(matches!(
            recover(&words, plain),
            Err(FogBankError::Transfer(_))
        ));
        // Two programs.
        let mut words = bank_words(VERTEX, &b1_rows(), None);
        let at = words.iter().rposition(|w| *w == PROGRAM | 1).unwrap();
        words[at] = PROGRAM | 2;
        assert_eq!(recover(&words, plain), Err(FogBankError::Program));
    }

    #[test]
    fn a_tint_selects_the_tinted_program() {
        let (microcode, directory) = program(&SLOTS);
        let fog = FogProgram {
            microcode: &microcode,
            directory: &directory,
        };
        let mut rows = b1_rows();
        rows[0].1[3] = 0.25f32.to_bits();
        let bank = copied(&bank_words(VERTEX, &rows, None));
        assert!(
            recover_fog_rows(&bank, [Some(fog), Some(fog)], 0)
                .unwrap()
                .tinted
        );
        assert!(
            recover_fog_rows(&bank, [None, Some(fog)], 0)
                .unwrap()
                .tinted
        );
        // Only the untinted program: the rows still come from it.
        assert!(
            !recover_fog_rows(&bank, [Some(fog), None], 0)
                .unwrap()
                .tinted
        );
        assert_eq!(
            recover_fog_rows(&bank, [None, None], 0),
            Err(FogBankError::NoProgram)
        );
    }

    #[test]
    fn b5_checks_the_computed_values() {
        let (microcode, directory) = program(&SLOTS);
        let fog = FogProgram {
            microcode: &microcode,
            directory: &directory,
        };
        let lower = 0.75f32;
        let values = FogValues {
            tinted: false,
            vertex_rows: VERTEX,
            fragment_rows: b1_rows().iter().map(|(_, r)| *r).collect(),
            bounds: [lower.to_bits(), 1f32.to_bits()],
        };
        let check = |min: f32, rows: &[(u32, [u32; 4])]| {
            let bank = copied(&bank_words(
                VERTEX,
                rows,
                Some([min.to_bits(), 1f32.to_bits()]),
            ));
            let recovered = recover_fog_rows(&bank, [Some(fog), None], 0).unwrap();
            check_against_bank(&values, &recovered)
        };
        assert_eq!(check(lower, &b1_rows()), Ok(()));
        assert_eq!(check(lower + 2f32.powi(-24), &b1_rows()), Ok(()));
        assert_eq!(
            check(lower + 2f32.powi(-20), &b1_rows()),
            Err(FogBankError::Bounds)
        );
        // Row 5 lane 2 may differ by one ulp; row 6 may not differ at all.
        let mut rows = b1_rows();
        rows[5].1[2] += 1;
        assert_eq!(check(lower, &rows), Ok(()));
        rows[5].1[2] += 1;
        assert_eq!(check(lower, &rows), Err(FogBankError::Row(5)));
        let mut rows = b1_rows();
        rows[6].1[0] ^= 1;
        assert_eq!(check(lower, &rows), Err(FogBankError::Row(6)));
        // No range in the bank.
        let bank = copied(&bank_words(VERTEX, &b1_rows(), None));
        let recovered = recover_fog_rows(&bank, [Some(fog), None], 0).unwrap();
        assert_eq!(
            check_against_bank(&values, &recovered),
            Err(FogBankError::NoBounds)
        );
    }
}
