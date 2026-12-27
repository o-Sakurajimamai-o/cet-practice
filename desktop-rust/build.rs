use std::env;
use std::fs;
use std::path::PathBuf;

const RT_ICON: u16 = 3;
const RT_GROUP_ICON: u16 = 14;
const ICON_GROUP_ID: u16 = 1;

fn u16_le(bytes: &[u8], offset: usize) -> u16 {
    u16::from_le_bytes([bytes[offset], bytes[offset + 1]])
}

fn u32_le(bytes: &[u8], offset: usize) -> u32 {
    u32::from_le_bytes([
        bytes[offset],
        bytes[offset + 1],
        bytes[offset + 2],
        bytes[offset + 3],
    ])
}

fn push_res_entry(out: &mut Vec<u8>, res_type: u16, res_id: u16, data: &[u8], flags: u16, lang: u16) {
    // 32-byte Win32 .res resource header (numeric type & name IDs)
    out.extend_from_slice(&(data.len() as u32).to_le_bytes()); // DataSize
    out.extend_from_slice(&32u32.to_le_bytes()); // HeaderSize
    out.extend_from_slice(&0xFFFFu16.to_le_bytes());
    out.extend_from_slice(&res_type.to_le_bytes()); // Type
    out.extend_from_slice(&0xFFFFu16.to_le_bytes());
    out.extend_from_slice(&res_id.to_le_bytes()); // Name
    out.extend_from_slice(&0u32.to_le_bytes()); // DataVersion
    out.extend_from_slice(&flags.to_le_bytes()); // MemoryFlags
    out.extend_from_slice(&lang.to_le_bytes()); // LanguageId
    out.extend_from_slice(&0u32.to_le_bytes()); // Version
    out.extend_from_slice(&0u32.to_le_bytes()); // Characteristics
    out.extend_from_slice(data);
    while out.len() % 4 != 0 {
        out.push(0);
    }
}

fn build_icon_res(ico: &[u8]) -> Result<Vec<u8>, String> {
    if ico.len() < 6 {
        return Err("icon.ico is too small".into());
    }
    let reserved = u16_le(ico, 0);
    let ico_type = u16_le(ico, 2);
    let count = u16_le(ico, 4) as usize;
    if reserved != 0 || ico_type != 1 || count == 0 {
        return Err(format!(
            "invalid icon.ico header (reserved={reserved}, type={ico_type}, count={count})"
        ));
    }
    let dir_end = 6 + count * 16;
    if ico.len() < dir_end {
        return Err("icon.ico directory is truncated".into());
    }

    let mut res = Vec::with_capacity(ico.len() + 512);
    // Standard 32-byte empty 32-bit RES header
    push_res_entry(&mut res, 0, 0, &[], 0, 0);

    let mut group = Vec::with_capacity(6 + count * 14);
    group.extend_from_slice(&ico[0..6]);

    for i in 0..count {
        let entry = &ico[6 + i * 16..6 + (i + 1) * 16];
        let size = u32_le(entry, 8) as usize;
        let offset = u32_le(entry, 12) as usize;
        let end = offset
            .checked_add(size)
            .ok_or_else(|| format!("icon.ico entry {i} offset overflow"))?;
        if end > ico.len() {
            return Err(format!("icon.ico entry {i} out of bounds"));
        }
        let icon_id = (i + 1) as u16;
        push_res_entry(&mut res, RT_ICON, icon_id, &ico[offset..end], 0x1030, 0x0409);

        // GRPICONDIRENTRY: first 12 bytes of ICONDIRENTRY + u16 nID
        group.extend_from_slice(&entry[0..12]);
        group.extend_from_slice(&icon_id.to_le_bytes());
    }

    push_res_entry(&mut res, RT_GROUP_ICON, ICON_GROUP_ID, &group, 0x1030, 0x0409);
    Ok(res)
}

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=../desktop/assets/icon.ico");

    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }

    let manifest_dir = PathBuf::from(env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR"));
    let icon_path = manifest_dir.join("../desktop/assets/icon.ico");
    let ico = fs::read(&icon_path)
        .unwrap_or_else(|e| panic!("failed to read {}: {e}", icon_path.display()));
    let res = build_icon_res(&ico).expect("failed to build Win32 icon resource");

    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR"));
    let res_path = out_dir.join("icon.res");
    fs::write(&res_path, res)
        .unwrap_or_else(|e| panic!("failed to write {}: {e}", res_path.display()));

    println!("cargo:rustc-link-arg-bins={}", res_path.display());
}
