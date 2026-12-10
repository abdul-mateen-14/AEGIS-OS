//! Build-time codegen for the private cutefish shell protocol.
//!
//! The XML is vendored verbatim from desktop/toolkit/protocols/ (the
//! toolkit's pinned submodule; never edited) — cutefish_shell_v1 lets the
//! trusted session client (the filemanager daemon started with
//! --desktop-socket) mark a surface as the desktop of an output. See
//! protocols/cutefish-shell-v1.xml for the full contract.
fn main() {
    let out_dir = std::env::var("OUT_DIR").unwrap();
    let out = std::path::Path::new(&out_dir).join("cutefish_shell_v1.rs");
    let xml = std::path::Path::new("protocols/cutefish-shell-v1.xml");
    wayland_scanner::generate_server_code(&xml, &out);
    println!("cargo:rerun-if-changed={}", xml.display());
}
