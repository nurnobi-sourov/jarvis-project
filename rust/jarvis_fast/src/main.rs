//! jarvis_fast — optional Rust helper for Jarvis local hot paths.
//!
//! Commands (stdout is machine-readable, one result per line):
//!   jarvis_fast scan <dir> <query> [max_results]
//!       Recursively find files whose name or text content contains
//!       <query> (case-insensitive). Prints "path\tline_no\tline".
//!       Skips .git, node_modules, __pycache__, binaries, files > 4 MiB.
//!   jarvis_fast ping
//!       Prints "ok" (used by Python to detect the helper).
//!
//! Python (core/rust_helper.py) falls back to a pure-Python scan when
//! this binary is absent, so Jarvis never depends on it.

use std::env;
use std::fs;
use std::io::{self, Read};
use std::path::{Path, PathBuf};

const SKIP_DIRS: [&str; 6] = [
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "target",
];
const MAX_FILE_BYTES: u64 = 4 * 1024 * 1024;

fn scan(dir: &Path, query: &str, max: usize, out: &mut Vec<String>) {
    if out.len() >= max {
        return;
    }
    let entries = match fs::read_dir(dir) {
        Ok(e) => e,
        Err(_) => return,
    };
    let mut paths: Vec<PathBuf> = entries.filter_map(|e| e.ok().map(|e| e.path())).collect();
    paths.sort();
    for path in paths {
        if out.len() >= max {
            return;
        }
        let name = path
            .file_name()
            .map(|n| n.to_string_lossy().to_lowercase())
            .unwrap_or_default();
        if path.is_dir() {
            if SKIP_DIRS.contains(&name.as_str()) || name.starts_with('.') && name != "." {
                continue;
            }
            scan(&path, query, max, out);
            continue;
        }
        if name.contains(query) {
            out.push(format!("{}\t0\t(filename match)", path.display()));
            if out.len() >= max {
                return;
            }
        }
        let meta = match fs::metadata(&path) {
            Ok(m) => m,
            Err(_) => continue,
        };
        if meta.len() > MAX_FILE_BYTES {
            continue;
        }
        let mut buf = Vec::new();
        if fs::File::open(&path)
            .and_then(|mut f| f.read_to_end(&mut buf))
            .is_err()
        {
            continue;
        }
        if buf.iter().take(1024).any(|&b| b == 0) {
            continue; // binary
        }
        let text = String::from_utf8_lossy(&buf);
        for (i, line) in text.lines().enumerate() {
            if line.to_lowercase().contains(query) {
                let shown: String = line.trim().chars().take(200).collect();
                out.push(format!("{}\t{}\t{}", path.display(), i + 1, shown));
                if out.len() >= max {
                    return;
                }
                break; // first hit per file is enough for the agent
            }
        }
    }
}

fn main() {
    let args: Vec<String> = env::args().collect();
    match args.get(1).map(|s| s.as_str()) {
        Some("ping") => println!("ok"),
        Some("scan") => {
            let dir = args.get(2).map(|s| s.as_str()).unwrap_or(".");
            let query = args.get(3).map(|s| s.to_lowercase()).unwrap_or_default();
            let max: usize = args
                .get(4)
                .and_then(|s| s.parse().ok())
                .unwrap_or(50)
                .clamp(1, 500);
            if query.is_empty() {
                eprintln!("usage: jarvis_fast scan <dir> <query> [max]");
                std::process::exit(2);
            }
            let mut out = Vec::new();
            scan(Path::new(dir), &query, max, &mut out);
            for line in out {
                println!("{line}");
            }
        }
        _ => {
            eprintln!("usage: jarvis_fast <ping|scan <dir> <query> [max]>");
            std::process::exit(2);
        }
    }
    let _ = io::stdout();
}
