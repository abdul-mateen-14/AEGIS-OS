//! aegis-compositor — the AEGIS Wayland compositor, in Rust.
//!
//! The foundation of the new system (W102): window management, output
//! composition and the Wayland server for the whole desktop, one process —
//! the role cutefish-compositor plays in its C++ stack.
//!
//! Adapted from Smithay's `minimal` example (MIT, © Smithay contributors),
//! the smallest complete compositor upstream ships, so the first build is
//! KNOWN-COMPILING; the AEGIS layer grows from here:
//!
//! - round 3: zwlr_layer_shell_v1 — the island and the shell dock as
//!   layer surfaces (island-core drives the geometry springs),
//! - round 4: the DRM/udev backend replaces the nested winit window for
//!   real hardware sessions + libinput seats,
//! - round 5: window decorations, the app switcher, workspace logic
//!   (the cutefish `shell/`, `decoration/`, `switcher/` modules mapped),
//! - round 6: the effects stack (blur — the QML shell's eternal battle —
//!   becomes a render-element pass here).

use std::sync::Arc;

use ::winit::event_loop::pump_events::PumpStatus;
use ::winit::dpi::LogicalSize;
use ::winit::window::WindowAttributes;
use smithay::{
    backend::{
        allocator::Fourcc,
        input::{InputEvent, InputTime, KeyboardKeyEvent},
        renderer::{
            Color32F, Frame, Renderer,
            element::{
                Element, Kind,
                solid::{SolidColorBuffer, SolidColorRenderElement},
                surface::{WaylandSurfaceRenderElement, render_elements_from_surface_tree},
                texture::{TextureBuffer, TextureRenderElement},
            },
            gles::{GlesRenderer, GlesTexture},
            utils::{draw_render_elements, on_commit_buffer_handler},
            ImportAll, ExportMem,
        },
        winit::{self, WinitEvent},
    },
    input::{Seat, SeatHandler, SeatState, keyboard::FilterResult},
    output::{Mode, Output, PhysicalProperties, Scale, Subpixel},
    reexports::wayland_server::{Display, protocol::{wl_buffer::WlBuffer, wl_seat}},
    utils::{Point, Rectangle, Serial, Size, Transform},
    wayland::{
        buffer::BufferHandler,
        compositor::{
            CompositorClientState, CompositorHandler, CompositorState, SurfaceAttributes, TraversalAction,
            with_states, with_surface_tree_downward,
        },
        fractional_scale::{FractionalScaleHandler, FractionalScaleManagerState},
        output::{OutputHandler, OutputManagerState},
        pointer_constraints::PointerConstraintsHandler,
        selection::{
            SelectionHandler,
            data_device::{DataDeviceHandler, DataDeviceState, WaylandDndGrabHandler},
        },
        shell::xdg::{PopupSurface, PositionerState, ToplevelSurface, XdgShellHandler, XdgShellState},
        shm::{ShmHandler, ShmState},
        viewporter::ViewporterState,
    },
};
use smithay::backend::allocator::dmabuf::Dmabuf;
use smithay::backend::allocator::{Format, Modifier};
use smithay::wayland::dmabuf::{
    DmabufFeedback, DmabufFeedbackBuilder, DmabufGlobal, DmabufHandler, DmabufState, ImportNotifier,
};
use wayland_protocols::xdg::shell::server::xdg_toplevel;
use wayland_server::{
    Client, DataInit, DisplayHandle, ListeningSocket, New, Resource, WEnum,
    backend::{ClientData, ClientId, DisconnectReason},
    protocol::{
        wl_buffer,
        wl_surface::{self, WlSurface},
    },
};
use smithay::wayland::{Dispatch2, GlobalDispatch2};
use std::os::unix::io::{AsRawFd, FromRawFd};
use std::os::unix::net::{UnixListener, UnixStream};

/// The private cutefish shell protocol, generated at compile time from the
/// vendored XML (`protocols/cutefish-shell-v1.xml`, a verbatim copy of
/// desktop/toolkit/protocols/). The trusted session client — the filemanager
/// daemon the session starts with `--desktop-socket` — binds `cutefish_shell_v1`
/// on its dedicated connection and marks a surface as the desktop of an
/// output: below every window, above the compositor's wallpaper, told the
/// work area its icons go in. It is an extension of plain xdg-shell: the
/// client still creates an ordinary xdg_toplevel, the metadata only adds the
/// role, focus policy and work area.
///
/// The scanner 0.31 macros generate code that resolves `wayland_server` and
/// the interface statics through `super`, so per the crate's documented
/// pattern the invocation lives in its own module that exposes both.
pub mod shell_v1 {
    use wayland_server;
    use wayland_server::protocol::*;

    pub mod __interfaces {
        use wayland_server::protocol::__interfaces::*;
        wayland_scanner::generate_interfaces!("./protocols/cutefish-shell-v1.xml");
    }
    use self::__interfaces::*;

    wayland_scanner::generate_server_code!("./protocols/cutefish-shell-v1.xml");
}
use shell_v1::cutefish_shell_surface_v1::{
    CutefishShellSurfaceV1, FocusPolicy, Request as CutefishShellSurfaceV1Request, Role,
};
use shell_v1::cutefish_shell_v1::{CutefishShellV1, Request as CutefishShellV1Request};

/// Work-area bands matching the baked-in chrome geometry (`docs/DESIGN-TOKENS.md`
/// §2.1/§2.2, same numbers as `chrome()`): the desktop window lays its icons
/// out between the top panel band and the bottom dock band.
const PANEL_BAND_H: i32 = 28;
const DOCK_BAND_H: i32 = 90; // dock 80 px + 10 px margin

/// The AEGIS abyss — the wallpaper base tone the whole shell floats on
/// (`docs/DESIGN-TOKENS.md` §1: #0B1020).
pub const ABYSS: (f32, f32, f32, f32) = (0.043, 0.063, 0.125, 1.0);

/// The shell chrome, drawn by the compositor itself until island-core grows a
/// real layer-shell binary: the top panel and the bottom dock plate, in the
/// `docs/DESIGN-TOKENS.md` glass recipe — ink #101216 at 52 % over the
/// wallpaper, white 14 % hairlines, accent #3E8BFF running dot, and the
/// §2.1/§2.2 geometry (panel 28 px; dock 549×80 with 10 px margin; five
/// 56×64 tiles with 2 px gaps). Flat quads via SolidColorRenderElement:
/// rounded corners, magnification and blur arrive with the actual shell
/// client. Drawn BELOW the client surfaces (chrome pass first).
pub fn chrome(size: Size<i32, smithay::utils::Physical>) -> Vec<SolidColorRenderElement> {
    const INK: (f32, f32, f32) = (0.0627, 0.0706, 0.0863); // #101216
    const GLASS_ALPHA: f32 = 0.52;
    const HAIRLINE_ALPHA: f32 = 0.14;
    const ACCENT: (f32, f32, f32) = (0.243, 0.545, 1.0); // #3E8BFF
    const PANEL_H: i32 = 28;
    const DOCK_W: i32 = 549;
    const DOCK_H: i32 = 80;
    const DOCK_MARGIN: i32 = 10;
    const TILE_W: i32 = 56;
    const TILE_H: i32 = 64;
    const TILE_GAP: i32 = 2;
    const TILES: i32 = 5;

    let (w, h) = (size.w, size.h);
    let mut out = Vec::new();
    let mut push = |loc: (i32, i32), sz: (i32, i32), color: Color32F| {
        out.push(SolidColorRenderElement::from_buffer(
            &SolidColorBuffer::new(sz, color),
            loc,
            1.0,
            1.0,
            Kind::Unspecified,
        ));
    };

    // Top panel: full-width glass bar, hairline bottom (§2.1).
    push((0, 0), (w, PANEL_H), Color32F::new(INK.0, INK.1, INK.2, GLASS_ALPHA));
    push((0, PANEL_H - 1), (w, 1), Color32F::new(1.0, 1.0, 1.0, HAIRLINE_ALPHA));

    // Dock plate, centered on the bottom edge (§2.2 Table 4), glass fill and
    // a white hairline frame.
    let dock_x = (w - DOCK_W) / 2;
    let dock_y = h - DOCK_H - DOCK_MARGIN;
    push((dock_x, dock_y), (DOCK_W, DOCK_H), Color32F::new(INK.0, INK.1, INK.2, GLASS_ALPHA));
    push((dock_x, dock_y), (DOCK_W, 1), Color32F::new(1.0, 1.0, 1.0, HAIRLINE_ALPHA));
    push((dock_x, dock_y + DOCK_H - 1), (DOCK_W, 1), Color32F::new(1.0, 1.0, 1.0, HAIRLINE_ALPHA));
    push((dock_x, dock_y), (1, DOCK_H), Color32F::new(1.0, 1.0, 1.0, HAIRLINE_ALPHA));
    push((dock_x + DOCK_W - 1, dock_y), (1, DOCK_H), Color32F::new(1.0, 1.0, 1.0, HAIRLINE_ALPHA));

    // Five app tiles (56×64, gap 2) centered in the plate; the first one
    // carries the 4 px accent running dot (4 px clear, §2.2).
    let tiles_w = TILES * TILE_W + (TILES - 1) * TILE_GAP;
    let tiles_x = dock_x + (DOCK_W - tiles_w) / 2;
    let tiles_y = dock_y + (DOCK_H - TILE_H) / 2;
    for i in 0..TILES {
        let tx = tiles_x + i * (TILE_W + TILE_GAP);
        push((tx, tiles_y), (TILE_W, TILE_H), Color32F::new(1.0, 1.0, 1.0, 0.10));
        if i == 0 {
            push(
                (tx + (TILE_W - 4) / 2, tiles_y + TILE_H - 8),
                (4, 4),
                Color32F::new(ACCENT.0, ACCENT.1, ACCENT.2, 1.0),
            );
        }
    }

    out
}

/// The shell sprites (scripts/gen-shell-sprites.py → committed PNGs, baked
/// into the binary so the deb carries no extra data files).
const WALLPAPER_PNG: &[u8] = include_bytes!("../assets/wallpaper.png");
const PANEL_PNG: &[u8] = include_bytes!("../assets/panel.png");

/// Decode a sprite PNG into a texture buffer. The generator saves RGBA, so
/// Fourcc::Abgr8888 (bytes R,G,B,A in DRM little-endian naming) always
/// matches and there is exactly one decode path.
fn sprite_buffer(
    renderer: &mut GlesRenderer,
    bytes: &[u8],
) -> Result<TextureBuffer<GlesTexture>, Box<dyn std::error::Error>> {
    let decoder = png::Decoder::new(std::io::Cursor::new(bytes));
    let mut reader = decoder.read_info()?;
    let mut data = vec![0; reader.output_buffer_size()];
    let info = reader.next_frame(&mut data)?;
    let size = Size::new(info.width as i32, info.height as i32);
    Ok(TextureBuffer::from_memory(
        renderer,
        &data[..info.buffer_size()],
        Fourcc::Abgr8888,
        size,
        false,
        1,
        Transform::Normal,
        None,
    )?)
}

/// The socket name clients connect to (`WAYLAND_DISPLAY=wayland-aegis`).
pub const WAYLAND_DISPLAY: &str = "wayland-aegis";

/// The shell process the compositor launches on startup; it speaks
/// layer-shell and owns the island + dock. Round 3.
pub const SHELL_PROCESS: &str = "aegis-shell";

/// The seed of window management: vertical stack layout. Pure math, so it
/// is testable without a display — the interactive wiring (focus, drag,
/// resize) lands with the input round.
pub fn stack_layout(
    output: Rectangle<i32, smithay::utils::Logical>,
    windows: usize,
) -> Vec<Rectangle<i32, smithay::utils::Logical>> {
    if windows == 0 {
        return Vec::new();
    }
    let h = output.size.h / windows as i32;
    (0..windows as i32)
        .map(|i| {
            let mut r = Rectangle::new((output.loc.x, output.loc.y + i * h).into(), output.size);
            r.size.h = h;
            r
        })
        .collect()
}

impl BufferHandler for AegisState {
    fn buffer_destroyed(&mut self, _buffer: &wl_buffer::WlBuffer) {}
}

impl DmabufHandler for AegisState {
    fn dmabuf_state(&mut self) -> &mut DmabufState {
        &mut self.dmabuf_state
    }

    fn dmabuf_imported(
        &mut self,
        _global: &DmabufGlobal,
        _dmabuf: Dmabuf,
        notifier: ImportNotifier,
    ) {
        // Ack the buffer; the actual GPU-side import happens at render time
        // through the GlesRenderer (llvmpipe: EGL_EXT_image_dma_buf_import).
        let _ = notifier.successful::<AegisState>();
    }
}

impl XdgShellHandler for AegisState {
    fn xdg_shell_state(&mut self) -> &mut XdgShellState {
        &mut self.xdg_shell_state
    }

    fn new_toplevel(&mut self, surface: ToplevelSurface) {
        // Boot-test forensics: the DIAG greps in qshot.py read this line to
        // prove whether the filemanager ever creates a window at all.
        tracing::info!(target: "aegis_compositor", "client created an xdg toplevel");
        // The private shell protocol promises work_area BEFORE the first
        // configure for desktop surfaces. If the client set its metadata
        // before creating the toplevel, send it now; otherwise the frame
        // loop sends it the moment the role lands.
        if let Some(meta) = self.desktop_surfaces.get_mut(surface.wl_surface()) {
            if meta.desktop {
                let (w, h) = self.last_size;
                if w > 0 {
                    let rect =
                        (0, PANEL_BAND_H, w, (h - PANEL_BAND_H - DOCK_BAND_H).max(0));
                    meta.shell_surface.work_area(rect.0, rect.1, rect.2, rect.3);
                    meta.sent = Some(rect);
                }
            }
        }
        surface.with_pending_state(|state| {
            state.states.set(xdg_toplevel::State::Activated);
        });
        surface.send_configure();
    }

    fn new_popup(&mut self, _surface: PopupSurface, _positioner: PositionerState) {
        // Popup positioning lands with the launcher round.
    }

    fn grab(&mut self, _surface: PopupSurface, _seat: wl_seat::WlSeat, _serial: Serial) {
        // Popup grabs land with the launcher round.
    }

    fn reposition_request(&mut self, _surface: PopupSurface, _positioner: PositionerState, _token: u32) {
        // Popup repositioning lands with the launcher round.
    }
}

impl SelectionHandler for AegisState {
    type SelectionUserData = ();
}

impl DataDeviceHandler for AegisState {
    fn data_device_state(&mut self) -> &mut DataDeviceState {
        &mut self.data_device_state
    }
}

impl WaylandDndGrabHandler for AegisState {}

impl CompositorHandler for AegisState {
    fn compositor_state(&mut self) -> &mut CompositorState {
        &mut self.compositor_state
    }

    fn client_compositor_state<'a>(&self, client: &'a Client) -> &'a CompositorClientState {
        &client.get_data::<ClientState>().unwrap().compositor_state
    }

    fn commit(&mut self, surface: &WlSurface) {
        tracing::debug!(target: "aegis_compositor", "client surface commit");
        if let Some(client) = surface.client() {
            if client
                .get_data::<ClientState>()
                .map(|d| d.trusted)
                .unwrap_or(false)
                && self.trusted_surfaces.insert(surface.clone())
            {
                tracing::info!(target: "aegis_compositor", "trusted client surface created");
            }
            if self.trusted_surfaces.contains(surface) {
                // The desktop window is transparent by design (desktopwindow.h:
                // "the icons over the whole output, transparent") — a commit
                // with no buffer is its initial map, and every later commit
                // carries the icon layer's buffer. Log the first buffered one
                // with its dimensions: that proves the client's render path
                // end to end and rules out a dummy 1x1 fallback buffer. The
                // desktop surface's buffer is also CLONED for the one-shot
                // content readback probe in the render pass, and the commit's
                // damage-rect count rides in the description (a client that
                // paints its icons commits full-screen damage; an empty view
                // commits tiny or empty damage).
                let buffered: Option<(String, Option<WlBuffer>)> = with_states(surface, |states| {
                    let mut attrs_guard = states.cached_state.get::<SurfaceAttributes>();
                    let attrs = attrs_guard.current();
                    match &attrs.buffer {
                        Some(smithay::wayland::compositor::BufferAssignment::NewBuffer(
                            buf,
                        )) => Some((
                            format!(
                                "{} {}, {} damage rects",
                                smithay::backend::renderer::buffer_dimensions(buf)
                                    .map(|d| format!("{}x{}", d.w, d.h))
                                    .unwrap_or_else(|| "unknown".into()),
                                match smithay::backend::renderer::buffer_has_alpha(buf) {
                                    Some(false) => "opaque",
                                    _ => "alpha",
                                },
                                attrs.damage.len()
                            ),
                            Some(buf.clone()),
                        )),
                        _ => None,
                    }
                });
                match buffered {
                    Some((desc, buf)) => {
                        if !self.first_buffered_logged {
                            self.first_buffered_logged = true;
                            tracing::info!(
                                target: "aegis_compositor",
                                "trusted surface first buffered commit: {}",
                                desc
                            );
                        }
                        tracing::info!(
                            target: "aegis_compositor",
                            "trusted surface commit: buffer=true ({})",
                            desc
                        );
                        // Capture the desktop layer's committed buffer once,
                        // for the render-pass readback that answers whether
                        // the client's texture actually carries pixels.
                        if self.desktop_surfaces.contains_key(surface)
                            && self.probe_buffer.is_none()
                        {
                            if let Some(buf) = buf {
                                self.probe_buffer = Some(buf);
                            }
                        }
                    }
                    None => {
                        tracing::info!(
                            target: "aegis_compositor",
                            "trusted surface commit: buffer=false"
                        );
                    }
                }
            }
        }
        on_commit_buffer_handler::<Self>(surface);
    }
}

impl ShmHandler for AegisState {
    fn shm_state(&self) -> &ShmState {
        &self.shm_state
    }
}

impl SeatHandler for AegisState {
    type KeyboardFocus = WlSurface;
    type PointerFocus = WlSurface;
    type TouchFocus = WlSurface;

    fn seat_state(&mut self) -> &mut SeatState<Self> {
        &mut self.seat_state
    }

    fn focus_changed(&mut self, _seat: &Seat<Self>, _focused: Option<&WlSurface>) {}
    fn cursor_image(&mut self, _seat: &Seat<Self>, _image: smithay::input::pointer::CursorImageStatus) {}
}

impl PointerConstraintsHandler for AegisState {}

/// Required by FractionalScaleManagerState::new — the only hook is "a client
/// instantiated wp_fractional_scale on a surface"; nothing to do here, the
/// preferred scale (1.0) is already the default.
impl FractionalScaleHandler for AegisState {}

/// Output events: a client bound the wl_output global. Nothing to track —
/// the toolkit drives everything from its own registry listeners.
impl OutputHandler for AegisState {}

/// Global user data for cutefish_shell_v1: advertises the protocol only to
/// the trusted session connection and hands every bound factory object the
/// request dispatcher below.
struct ShellV1Global;

impl GlobalDispatch2<CutefishShellV1, AegisState> for ShellV1Global {
    fn bind(
        &self,
        _state: &mut AegisState,
        _handle: &DisplayHandle,
        _client: &Client,
        resource: New<CutefishShellV1>,
        data_init: &mut DataInit<'_, AegisState>,
    ) {
        data_init.init(resource, ShellV1Requests);
    }

    fn can_view(&self, client: &Client) -> bool {
        client
            .get_data::<ClientState>()
            .map(|d| d.trusted)
            .unwrap_or(false)
    }
}

/// Requests on the cutefish_shell_v1 factory object.
struct ShellV1Requests;

impl Dispatch2<CutefishShellV1, AegisState> for ShellV1Requests {
    fn request(
        &self,
        state: &mut AegisState,
        _client: &Client,
        resource: &CutefishShellV1,
        request: CutefishShellV1Request,
        _dhandle: &DisplayHandle,
        data_init: &mut DataInit<'_, AegisState>,
    ) {
        match request {
            CutefishShellV1Request::GetShellSurface { id, surface } => {
                if state.desktop_surfaces.contains_key(&surface) {
                    // error::role = 0 — the surface already has shell metadata.
                    resource.post_error(
                        0u32,
                        "the wl_surface already has a cutefish_shell_surface_v1",
                    );
                    return;
                }
                let shell_surface =
                    data_init.init(id, ShellSurfaceData { surface: surface.clone() });
                state.desktop_surfaces.insert(
                    surface,
                    DesktopMeta {
                        shell_surface,
                        desktop: false,
                        no_focus: false,
                        sent: None,
                    },
                );
                tracing::info!(target: "aegis_compositor", "trusted client extended a surface with shell metadata");
            }
            CutefishShellV1Request::Destroy => {}
        }
    }
}

/// Per-object user data tying a cutefish_shell_surface_v1 to its wl_surface.
struct ShellSurfaceData {
    surface: WlSurface,
}

impl Dispatch2<CutefishShellSurfaceV1, AegisState> for ShellSurfaceData {
    fn request(
        &self,
        state: &mut AegisState,
        _client: &Client,
        _resource: &CutefishShellSurfaceV1,
        request: CutefishShellSurfaceV1Request,
        _dhandle: &DisplayHandle,
        _data_init: &mut DataInit<'_, AegisState>,
    ) {
        match request {
            CutefishShellSurfaceV1Request::SetRole { role } => {
                if let Some(meta) = state.desktop_surfaces.get_mut(&self.surface) {
                    // role::desktop; anything else keeps it a plain window.
                    meta.desktop = matches!(role, WEnum::Value(Role::Desktop));
                    tracing::info!(target: "aegis_compositor", "trusted surface role: desktop={}", meta.desktop);
                }
            }
            CutefishShellSurfaceV1Request::SetFocusPolicy { policy } => {
                if let Some(meta) = state.desktop_surfaces.get_mut(&self.surface) {
                    // focus_policy::no_focus.
                    meta.no_focus = matches!(policy, WEnum::Value(FocusPolicy::NoFocus));
                }
            }
            CutefishShellSurfaceV1Request::Activate => {
                // Trusted activation: no input serial required. The desktop
                // takes the keyboard once, when it is first shown.
                if let Some(meta) = state.desktop_surfaces.get(&self.surface) {
                    if meta.desktop && !meta.no_focus {
                        if let Some(keyboard) = state.seat.get_keyboard() {
                            keyboard.set_focus(state, Some(self.surface.clone()), 0.into());
                        }
                    }
                }
            }
            CutefishShellSurfaceV1Request::SetOutput { name: _ } => {
                // One nested output; every desktop covers it. The name is
                // accepted and ignored.
            }
            CutefishShellSurfaceV1Request::Destroy => {
                state.desktop_surfaces.remove(&self.surface);
            }
        }
    }
}

// The bridge smithay's pinned stack expects: wayland_server::Dispatch /
// GlobalDispatch for AegisState are satisfied through smithay's Dispatch2 /
// GlobalDispatch2 (implemented above on the user-data types) via this
// delegation macro — without it, DataInit::init has no way to see our user
// data ("ShellSurfaceData: Dispatch2<_, AegisState> is not satisfied").
smithay::delegate_dispatch2!(AegisState);

/// Receive one handed-over fd over the session control channel: ONE data
/// byte plus an SCM_RIGHTS control message (session shellconnection.cpp
/// sendFd). Ok(Some(fd)) = a Wayland connection end for insert_client;
/// Ok(None) = nothing readable right now; Err = the connection is gone.
fn recv_shell_fd(conn: &UnixStream) -> Result<Option<i32>, ()> {
    let mut byte = [0u8; 1];
    let mut iov = libc::iovec { iov_base: byte.as_mut_ptr().cast(), iov_len: 1 };
    let mut cmsg = [0u8; 64];
    let mut msg: libc::msghdr = unsafe { std::mem::zeroed() };
    msg.msg_iov = &mut iov;
    msg.msg_iovlen = 1;
    msg.msg_control = cmsg.as_mut_ptr().cast();
    msg.msg_controllen = cmsg.len();
    let n = unsafe {
        libc::recvmsg(conn.as_raw_fd(), &mut msg, libc::MSG_DONTWAIT | libc::MSG_CMSG_CLOEXEC)
    };
    if n < 0 {
        let err = std::io::Error::last_os_error();
        return if err.kind() == std::io::ErrorKind::WouldBlock {
            Ok(None)
        } else {
            Err(())
        };
    }
    if n == 0 {
        return Err(()); // EOF: the session closed its end
    }
    let mut header = unsafe { libc::CMSG_FIRSTHDR(&msg) };
    while !header.is_null() {
        let (level, ctype) = unsafe { ((*header).cmsg_level, (*header).cmsg_type) };
        if level == libc::SOL_SOCKET && ctype == libc::SCM_RIGHTS {
            let fd = unsafe { *(libc::CMSG_DATA(header) as *const i32) };
            return Ok(Some(fd));
        }
        header = unsafe { libc::CMSG_NXTHDR(&msg, header) };
    }
    Ok(None)
}

struct AegisState {
    compositor_state: CompositorState,
    xdg_shell_state: XdgShellState,
    shm_state: ShmState,
    seat_state: SeatState<Self>,
    data_device_state: DataDeviceState,
    // Globals every cutefish-toolkit client binds at startup and DIES without
    // (toolkit src/wayland/connection.cpp: "the compositor lacks a required
    // global" — run 98ce952: cutefish-services crash-looping on exactly this).
    // Never read directly: they must merely STAY ALIVE here — dropping them
    // revokes the Wayland globals and every client would die again.
    #[allow(dead_code)]
    viewporter_state: ViewporterState,
    #[allow(dead_code)]
    fractional_scale_state: FractionalScaleManagerState,
    /// zxdg_output_manager_v1 global: the toolkit reads output names from
    /// zxdg_output_v1 (wayland/connection.cpp), falling back to "" when the
    /// manager is absent — both paths work, but the names must match what the
    /// work_area events carry.
    #[allow(dead_code)]
    output_manager_state: OutputManagerState,
    /// The compositor's single Output. The wl_output global created from it is
    /// what lets the trusted client's DesktopWindow::placeOn() resolve a size
    /// (desktopwindow.cpp:236-251: an empty outputs() list leaves size at 0
    /// and returns before setDesktopRole/show — the desktop never appears).
    /// Kept alive here the same way as the viewporter state.
    output: Option<Output>,
    /// One-shot flag: the first trusted commit that carried a buffer is logged
    /// with its dimensions (a real window-sized alpha buffer proves the
    /// client's render path end to end).
    first_buffered_logged: bool,
    /// The desktop surface's committed buffer, captured once at commit for
    /// the render-pass content readback (import_buffer + copy_texture +
    /// map_texture through the public ExportMem API) — answers whether the
    /// client's texture carries pixels at all.
    probe_buffer: Option<WlBuffer>,
    /// One-shot flag guarding the readback probe.
    readback_logged: bool,

    seat: Seat<Self>,

    /// Surfaces carrying cutefish_shell_surface_v1 metadata — the desktop
    /// window(s) of the trusted shell client. Desktops render below every
    /// other window and above the compositor wallpaper, cover their output
    /// and never take keyboard focus unless the trusted client asks via
    /// `activate`.
    desktop_surfaces: std::collections::HashMap<WlSurface, DesktopMeta>,
    /// Every surface of a trusted client, registered on its first commit.
    /// The desktop shell does not go through xdg_shell, so the render pass
    /// must enumerate this set explicitly — the filemanager's desktop window
    /// was admitted, committed buffers, and still never reached the
    /// framebuffer because only xdg toplevels were drawn (run 207195c).
    trusted_surfaces: std::collections::HashSet<WlSurface>,
    /// Last known output size, for the work_area event the desktop window
    /// needs before its first configure.
    last_size: (i32, i32),
    /// linux-dmabuf support: the toolkit client initializes EGL on the
    /// Wayland platform (gpu/egl_context.cpp, EGL_PLATFORM_WAYLAND_KHR) and
    /// std::exit(1)s if the compositor cannot receive dmabufs — without this
    /// global Mesa's client EGL fails ("failed to create dri2 screen") and
    /// the filemanager dies seconds after start. Buffers are imported at
    /// render time through the GlesRenderer (llvmpipe exposes
    /// EGL_EXT_image_dma_buf_import).
    #[allow(dead_code)]
    dmabuf_state: DmabufState,
    #[allow(dead_code)]
    dmabuf_global: DmabufGlobal,
}

/// The cutefish_shell_surface_v1 metadata of one trusted-client surface.
struct DesktopMeta {
    /// The typed handle, for sending `work_area` when the output changes.
    shell_surface: CutefishShellSurfaceV1,
    /// role == desktop (enum value 0). Non-desktop metadata keeps the surface
    /// an ordinary window.
    desktop: bool,
    /// focus_policy == no_focus (enum value 1).
    no_focus: bool,
    /// The last work_area rect we sent, so we only resend on change.
    sent: Option<(i32, i32, i32, i32)>,
}

/// The upstream session contract (session/compositorprocess.cpp in
/// cutefishos/cutefish-core + cutefish-toolkit src/base/process.h):
/// cutefish-session spawns this compositor as
/// `cutefish-compositor --socket <name> --ready-fd <fd>
/// [--shell-control-socket <path>] [--xwayland-ready-file <path>]` and waits
/// up to 15 s for ONE 'R' byte on the ready fd (handed over as descriptor 3,
/// toolkit kInheritedFd) before it starts daemons and the desktop shell.
/// No marker -> "Compositor startup timed out" -> the session tears down the
/// whole X tree (run b817fa7: EGL/GLES initialized fine, then exactly that
/// 15 s timeout). --shell-control-socket is now REAL: the compositor listens
/// there, and every fd the session hands over ('S' byte + SCM_RIGHTS,
/// shellconnection.cpp) becomes a trusted Wayland client — that is the
/// connection the filemanager's --desktop-socket lands on, and the only one
/// that sees cutefish_shell_v1. --xwayland-ready-file stays parsed-and-
/// ignored (no nested Xwayland yet; upstream degrades to native Wayland).
pub struct SessionArgs {
    /// Name of the Wayland socket to bind (`--socket`); also re-exported as
    /// WAYLAND_DISPLAY for the shell clients.
    socket: String,
    /// Ready-pipe write end (`--ready-fd`): write 'R' once the backend and
    /// the socket are live. None when started bare (`aegis-compositor`).
    ready_fd: Option<i32>,
    /// The session's control channel (`--shell-control-socket <path>`):
    /// the session connects and hands over trusted shell connection fds
    /// (one 'S' byte + SCM_RIGHTS per handed-over client, shellconnection.cpp).
    shell_control_socket: Option<String>,
}

fn parse_session_args() -> SessionArgs {
    let mut args = SessionArgs {
        socket: WAYLAND_DISPLAY.to_string(),
        ready_fd: None,
        shell_control_socket: None,
    };
    let mut argv = std::env::args().skip(1);
    while let Some(flag) = argv.next() {
        match flag.as_str() {
            "--socket" => {
                if let Some(name) = argv.next() {
                    args.socket = name;
                }
            }
            "--ready-fd" => {
                if let Some(fd) = argv.next().and_then(|v| v.parse::<i32>().ok()) {
                    args.ready_fd = Some(fd);
                }
            }
            "--shell-control-socket" => {
                if let Some(path) = argv.next() {
                    args.shell_control_socket = Some(path);
                }
            }
            // Accepted for protocol compatibility; no behavior behind it yet.
            "--xwayland-ready-file" => {
                let _ = argv.next();
            }
            _ => {}
        }
    }
    args
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    if let Ok(env_filter) = tracing_subscriber::EnvFilter::try_from_default_env() {
        tracing_subscriber::fmt().with_env_filter(env_filter).init();
    } else {
        tracing_subscriber::fmt().init();
    }

    run_winit(parse_session_args())
}

pub fn run_winit(args: SessionArgs) -> Result<(), Box<dyn std::error::Error>> {
    let mut display: Display<AegisState> = Display::new()?;
    // Mutable: insert_client (the trusted shell connections handed over by
    // the session) takes &mut self in wayland-server 0.31.14.
    let mut dh = display.handle();

    let compositor_state = CompositorState::new::<AegisState>(&dh);
    let shm_state = ShmState::new::<AegisState>(&dh, vec![]);
    let mut seat_state = SeatState::new();
    let seat = seat_state.new_wl_seat(&dh, "winit");

    // linux-dmabuf, version 4 with a default feedback — BEFORE the state
    // literal (create_global_with_default_feedback takes &mut self; the state
    // then moves into AegisState and must stay alive, same rule as the
    // viewporter). Mesa clients refuse EGL-on-Wayland with anything less
    // than v4 or wl_drm (anvil: "egl on Mesa requires either v4 or wl_drm"),
    // and the toolkit std::exit(1)s when that fails — this global IS the
    // difference between the filemanager living and dying. No DRM device
    // exists in this VM, so the feedback's main device is 0 and only linear
    // ARGB/XRGB are advertised; llvmpipe allocates memfd-backed dmabufs on
    // both the client and the compositor side.
    let mut dmabuf_state = DmabufState::new();
    let dmabuf_feedback: DmabufFeedback = DmabufFeedbackBuilder::new(
        0,
        [
            Format { code: Fourcc::Argb8888, modifier: Modifier::Linear },
            Format { code: Fourcc::Xrgb8888, modifier: Modifier::Linear },
        ],
    )
    .build()
    .map_err(|e| format!("dmabuf feedback build failed: {e}"))?;
    let dmabuf_global =
        dmabuf_state.create_global_with_default_feedback::<AegisState>(&dh, &dmabuf_feedback);

    let mut state = {
        AegisState {
            compositor_state,
            xdg_shell_state: XdgShellState::new::<AegisState>(&dh),
            shm_state,
            seat_state,
            data_device_state: DataDeviceState::new::<AegisState>(&dh),
            viewporter_state: ViewporterState::new::<AegisState>(&dh),
            fractional_scale_state: FractionalScaleManagerState::new::<AegisState>(&dh),
            output_manager_state: OutputManagerState::new_with_xdg_output::<AegisState>(&dh),
            output: None,
            first_buffered_logged: false,
            probe_buffer: None,
            readback_logged: false,
            seat,
            desktop_surfaces: std::collections::HashMap::new(),
            trusted_surfaces: std::collections::HashSet::new(),
            last_size: (0, 0),
            dmabuf_state,
            dmabuf_global,
        }
    };

    // The private shell protocol global. ShellV1Global::can_view keeps it
    // invisible to every client except the trusted session connection — the
    // XML's "only on the one trusted connection" contract, enforced natively.
    let _cutefish_shell_global =
        dh.create_global::<AegisState, CutefishShellV1, ShellV1Global>(1, ShellV1Global);

    let listener = ListeningSocket::bind(&args.socket).unwrap();
    let mut clients = Vec::new();

    // The session's control channel (ShellConnection, cutefish-core): it
    // connects to --shell-control-socket and hands over trusted shell
    // connection fds, one 'S' byte + SCM_RIGHTS each. Each fd is one end of a
    // socketpair whose other end the session passed to cutefish-filemanager
    // as --desktop-socket; admitting it here is what turns the filemanager's
    // --daemon into an actual desktop window (startDesktop -> hasShell ->
    // DesktopWindow). Without this channel the session logs "there will be
    // no desktop" and the filemanager never opens a window.
    let control_listener = match &args.shell_control_socket {
        Some(path) => {
            let _ = std::fs::remove_file(path);
            match UnixListener::bind(path) {
                Ok(l) => {
                    let _ = l.set_nonblocking(true);
                    tracing::info!(target: "aegis_compositor", "session control socket live: {path}");
                    Some(l)
                }
                Err(e) => {
                    tracing::warn!(target: "aegis_compositor", "control socket {path}: {e} — the session will run without the private shell protocols");
                    None
                }
            }
        }
        None => None,
    };
    let mut control_conns: Vec<UnixStream> = Vec::new();

    // winit 0.31 picks the Wayland backend whenever WAYLAND_DISPLAY or
    // WAYLAND_SOCKET is present in the env (the old WINIT_UNIX_BACKEND
    // override is gone) — but this compositor RENDERS THROUGH Xorg (nested
    // winit on vt1) and SERVES Wayland to its own clients. Upstream's
    // session manager exports WAYLAND_DISPLAY for its real-Wayland-compositor
    // design; drop both vars so winit selects the X11 backend (DISPLAY=:0
    // comes from xinit). Run 47630223442/2d0716b proved the failure mode:
    // winit-wayland-0.31.0-beta.4 "NoCompositor" -> "Compositor did not
    // confirm startup" -> xinit exits -> frozen console frame. WAYLAND_DISPLAY
    // is re-exported below, after the backend is up, for the shell clients.
    unsafe {
        std::env::remove_var("WAYLAND_DISPLAY");
        std::env::remove_var("WAYLAND_SOCKET");
    }
    // Belt and braces: the session tree reaches us through several upstream
    // layers (xinit client env, the session script, cutefish-session's spawn)
    // and run b5c7a41/91d5876 proved the chain can arrive with NO display
    // variable at all. Rather than dying at winit init, default to Xorg's :0 —
    // the server THIS session owns on vt1 (same user, cookie in the default
    // ~/.Xauthority).
    if std::env::var_os("DISPLAY").is_none()
        && std::env::var_os("WAYLAND_DISPLAY").is_none()
        && std::env::var_os("WAYLAND_SOCKET").is_none()
    {
        std::env::set_var("DISPLAY", ":0");
    }
    // Fullscreen is NOT expressible: winit-core 0.31.0-beta.4 keeps the
    // Fullscreen enum private (CI compile proved it). The screenshots VM's
    // framebuffer is 1280x800 — the same as smithay's default surface size —
    // so a 1280x800 borderless-default window at (0,0) fills the screen.
    let (mut backend, mut winit) = winit::init_from_attributes::<GlesRenderer>(
        WindowAttributes::default()
            .with_title("AEGIS OS")
            .with_surface_size(LogicalSize::new(1280.0, 800.0)),
    )?;

    let start_time = std::time::Instant::now();

    // The wl_output global, created BEFORE the ready byte: the session only
    // starts the desktop shell once it reads 'R', and the filemanager's
    // placeOn() needs outputs() non-empty at that point (desktopwindow.cpp
    // bails out on an empty list before ever calling setDesktopRole/show).
    // PhysicalProperties carry the real panel size when one exists; the VM
    // has none, so a standard 320x240 panel description plus the winit
    // framebuffer's mode is what clients see.
    {
        let winit_size = backend.window_size();
        let output = Output::new(
            "aegis-virtual".into(),
            PhysicalProperties {
                size: (320, 240).into(),
                subpixel: Subpixel::Unknown,
                make: "AEGIS".into(),
                model: "Virtual".into(),
                serial_number: "0".into(),
            },
        );
        let output_mode = Mode {
            size: winit_size,
            refresh: 60_000,
        };
        output.set_preferred(output_mode);
        output.change_current_state(
            Some(output_mode),
            Some(Transform::Normal),
            Some(Scale::Integer(1)),
            Some(Point::<i32, smithay::utils::Logical>::from((0, 0))),
        );
        let global = output.create_global::<AegisState>(&dh);
        state.output = Some(output);
        tracing::info!(target: "aegis_compositor", "output global live: {global:?} ({}x{})", winit_size.w, winit_size.h);
    }

    let keyboard = state.seat.add_keyboard(Default::default(), 200, 200).unwrap();

    unsafe { std::env::set_var("WAYLAND_DISPLAY", &args.socket) };
    // The ready marker (see SessionArgs): socket bound, winit X11 backend and
    // EGL live — cutefish-session may now start its daemons and the desktop
    // shell. Kept open for the process lifetime: dropping the File would
    // close the write end while the session may still watch the pipe.
    if let Some(fd) = args.ready_fd {
        use std::io::Write;
        use std::os::unix::io::FromRawFd;
        let mut ready = unsafe { std::fs::File::from_raw_fd(fd) };
        let _ = ready.write_all(b"R");
        let _ = ready.flush();
        std::mem::forget(ready);
    }
    // The shell process (island + dock, layer-shell clients). Until round
    // 3 it does not exist yet — degrade quietly like upstream does.
    std::process::Command::new(SHELL_PROCESS).spawn().ok();

    // The shell look, loaded once on the first frame: wallpaper.png (aurora
    // ink + dock with the five real cutefish icons + island clock, baked in,
    // drawn below every window) and panel.png (28 px glass strip, drawn above
    // them). Flat chrome quads stay as the fallback when the sprites fail.
    let mut sprites: Option<(TextureBuffer<GlesTexture>, TextureBuffer<GlesTexture>)> = None;
    let mut sprite_tried = false;
    // One-shot render diagnostics: the first frame where the trusted client's
    // surfaces actually produce render elements (or silently don't) answers
    // whether the stall is client-side (no buffer) or compositor-side (import).
    let mut desktop_draw_logged = false;
    let mut window_draw_logged = false;

    loop {
        let status = winit.dispatch_new_events(|event| match event {
            WinitEvent::Resized { .. } => {}
            WinitEvent::Input(event) => match event {
                InputEvent::Keyboard { event } => {
                    keyboard.input::<(), _>(
                        &mut state,
                        event.key_code(),
                        event.state(),
                        0.into(),
                        InputTime::now(),
                        |_, _, _| {
                            //
                            FilterResult::Forward
                        },
                    );
                }
                InputEvent::PointerMotionAbsolute { .. } => {
                    if let Some(surface) = state
                        .xdg_shell_state
                        .toplevel_surfaces()
                        .iter()
                        .find(|s| !state.desktop_surfaces.contains_key(s.wl_surface()))
                        .cloned()
                    {
                        let surface = surface.wl_surface().clone();
                        keyboard.set_focus(&mut state, Some(surface), 0.into());
                    };
                }
                _ => {}
            },
            _ => (),
        });

        match status {
            PumpStatus::Continue => (),
            PumpStatus::Exit(_) => return Ok(()),
        };

        let size = backend.window_size();
        state.last_size = (size.w, size.h);
        let damage = Rectangle::from_size(size);
        // The trusted desktop window(s) get their work_area (the output less
        // the baked-in panel and dock bands) on change, as the private shell
        // protocol promises.
        for meta in state.desktop_surfaces.values_mut() {
            if meta.desktop {
                let rect = (
                    0,
                    PANEL_BAND_H,
                    size.w,
                    (size.h - PANEL_BAND_H - DOCK_BAND_H).max(0),
                );
                if meta.sent != Some(rect) {
                    meta.shell_surface.work_area(rect.0, rect.1, rect.2, rect.3);
                    meta.sent = Some(rect);
                }
            }
        }
        {
            let (renderer, mut framebuffer) = backend.bind().unwrap();
            let mut desktop_elements =
                Vec::<WaylandSurfaceRenderElement<GlesRenderer>>::new();
            let mut window_elements =
                Vec::<WaylandSurfaceRenderElement<GlesRenderer>>::new();
            for surface in state.xdg_shell_state.toplevel_surfaces() {
                let elems = render_elements_from_surface_tree(
                    renderer,
                    surface.wl_surface(),
                    (0, 0),
                    1.0,
                    1.0,
                    Kind::Unspecified,
                );
                if state.desktop_surfaces.contains_key(surface.wl_surface()) {
                    desktop_elements.extend(elems);
                } else {
                    window_elements.extend(elems);
                }
            }

            // The trusted shell client's surfaces never go through xdg_shell —
            // the desktop window carries cutefish_shell_surface_v1 metadata, so
            // draw them from the trusted-surface set: metadata'd surfaces sit
            // below every ordinary window, the rest above the desktop layer.
            for surface in state.trusted_surfaces.iter() {
                if !surface.is_alive() {
                    continue;
                }
                let elems = render_elements_from_surface_tree(
                    renderer,
                    surface,
                    (0, 0),
                    1.0,
                    1.0,
                    Kind::Unspecified,
                );
                if elems.is_empty() {
                    continue;
                }
                if state.desktop_surfaces.contains_key(surface) {
                    desktop_elements.extend(elems);
                } else {
                    window_elements.extend(elems);
                }
            }

            if !desktop_draw_logged && !desktop_elements.is_empty() {
                desktop_draw_logged = true;
                let geoms: Vec<String> = desktop_elements
                    .iter()
                    .map(|e| {
                        let g = e.geometry(smithay::utils::Scale::from(1.0));
                        format!("{}x{}@{},{}", g.size.w, g.size.h, g.loc.x, g.loc.y)
                    })
                    .collect();
                let buffer_info: Vec<String> = state
                    .desktop_surfaces
                    .keys()
                    .map(|s| {
                        with_states(s, |states| {
                            let mut attrs_guard =
                                states.cached_state.get::<SurfaceAttributes>();
                            let attrs = attrs_guard.current();
                            match &attrs.buffer {
                                Some(
                                    smithay::wayland::compositor::BufferAssignment::NewBuffer(
                                        buf,
                                    ),
                                ) => format!(
                                    "{} {}",
                                    smithay::backend::renderer::buffer_dimensions(buf)
                                        .map(|d| format!("{}x{}", d.w, d.h))
                                        .unwrap_or_else(|| "unknown".into()),
                                    match smithay::backend::renderer::buffer_has_alpha(buf) {
                                        Some(false) => "opaque".to_string(),
                                        _ => "alpha".to_string(),
                                    }
                                ),
                                _ => "none".into(),
                            }
                        })
                    })
                    .collect();
                tracing::info!(
                    target: "aegis_compositor",
                    "desktop surface rendering: {} element(s) geometry=[{}] buffer=[{}]",
                    desktop_elements.len(),
                    geoms.join(", "),
                    buffer_info.join(", ")
                );
            }
            // One-shot content readback: import the desktop surface's
            // committed buffer directly through the public ImportMem API and
            // count non-black pixels in its top-left 512x512. An empty
            // texture means the client's desktop view paints nothing
            // (client-side); pixels present means the element->frame path
            // drops them (compositor-side). Runs BEFORE the frame takes its
            // mutable renderer borrow, like the sprite loader below.
            if !state.readback_logged {
                if let Some(buf) = state.probe_buffer.clone() {
                    if let Some(surface) = state.desktop_surfaces.keys().next().cloned() {
                        state.readback_logged = true;
                        let dims = smithay::backend::renderer::buffer_dimensions(&buf);
                        let btype = smithay::backend::renderer::buffer_type(&buf);
                        let outcome: Result<String, String> = with_states(&surface, |states| {
                            let full: Vec<
                                smithay::utils::Rectangle<i32, smithay::utils::Buffer>,
                            > = dims
                                .iter()
                                .map(|d| smithay::utils::Rectangle::from_size(*d))
                                .collect();
                            match renderer.import_buffer(&buf, Some(states), &full) {
                                Some(Ok(tex)) => {
                                    let d = dims.ok_or_else(|| "no dims".to_string())?;
                                    let w = d.w.clamp(1, 512);
                                    let h = d.h.clamp(1, 512);
                                    let region = smithay::utils::Rectangle::from_size(
                                        smithay::utils::Size::from((w, h)),
                                    );
                                    let mapping = renderer
                                        .copy_texture(&tex, region, Fourcc::Argb8888)
                                        .map_err(|e| format!("copy_texture: {e}"))?;
                                    let bytes = renderer
                                        .map_texture(&mapping)
                                        .map_err(|e| format!("map_texture: {e}"))?;
                                    let nonblack = bytes
                                        .as_chunks::<4>()
                                        .0
                                        .iter()
                                        .filter(|p| p[0] > 8 || p[1] > 8 || p[2] > 8 || p[3] > 8)
                                        .count();
                                    Ok(format!(
                                        "{}/{} pixels non-black in {}x{}",
                                        nonblack,
                                        w * h,
                                        w,
                                        h
                                    ))
                                }
                                Some(Err(e)) => Err(format!("import: {e}")),
                                None => Err("unknown buffer type".into()),
                            }
                        });
                        tracing::info!(
                            target: "aegis_compositor",
                            "client buffer probe: type={:?} dims={:?} readback={}",
                            btype,
                            dims,
                            outcome.unwrap_or_else(|e| format!("ERR {e}"))
                        );
                    }
                }
            }
            if !window_draw_logged && !window_elements.is_empty() {
                window_draw_logged = true;
                tracing::info!(
                    target: "aegis_compositor",
                    "client window rendering: {} element(s)",
                    window_elements.len()
                );
            }

            // Load the sprites BEFORE the frame takes its mutable borrow of
            // the renderer (E0499: frame and import_memory both need &mut).
            if !sprite_tried {
                sprite_tried = true;
                let loaded = sprite_buffer(renderer, WALLPAPER_PNG).and_then(|wall| {
                    sprite_buffer(renderer, PANEL_PNG).map(|panel| (wall, panel))
                });
                match loaded {
                    Ok(pair) => sprites = Some(pair),
                    Err(e) => {
                        tracing::warn!("shell sprites unavailable, flat-chrome fallback: {e}");
                        sprites = None;
                    }
                }
            }

            let mut frame = renderer
                .render(&mut framebuffer, size, Transform::Flipped180)
                .unwrap();
            frame.clear(Color32F::new(ABYSS.0, ABYSS.1, ABYSS.2, ABYSS.3), &[damage]).unwrap();

            // Wallpaper sprite below every client surface. SolidColorRender-
            // Element and TextureRenderElement implement Element<R> for every
            // renderer, so unlike the surface pass they cannot pin R — anchor
            // the renderer generic only (E0107: the function takes <R, S, E>).
            if let Some((wall, _)) = &sprites {
                let elem = TextureRenderElement::from_texture_buffer(
                    (0.0, 0.0),
                    wall,
                    None,
                    None,
                    None,
                    Kind::Unspecified,
                );
                draw_render_elements::<GlesRenderer, _, _>(&mut frame, 1.0, &[elem], &[damage])
                    .unwrap();
            } else {
                draw_render_elements::<GlesRenderer, _, _>(&mut frame, 1.0, &chrome(size), &[damage])
                    .unwrap();
            }
            // Desktop windows of the trusted client: above the wallpaper,
            // below every ordinary window. The window itself is transparent
            // (desktopwindow.h: "the icons over the whole output,
            // transparent") — only its icons paint pixels.
            if !desktop_elements.is_empty() {
                draw_render_elements(&mut frame, 1.0, &desktop_elements, &[damage]).unwrap();
            }
            draw_render_elements(&mut frame, 1.0, &window_elements, &[damage]).unwrap();
            // The panel strip floats above the windows.
            if let Some((_, panel)) = &sprites {
                let elem = TextureRenderElement::from_texture_buffer(
                    (0.0, 0.0),
                    panel,
                    None,
                    None,
                    None,
                    Kind::Unspecified,
                );
                draw_render_elements::<GlesRenderer, _, _>(&mut frame, 1.0, &[elem], &[damage])
                    .unwrap();
            }
            // We rely on the nested compositor to do the sync for us
            let _ = frame.finish().unwrap();

            for surface in state.xdg_shell_state.toplevel_surfaces() {
                send_frames_surface_tree(surface.wl_surface(), start_time.elapsed().as_millis() as u32);
            }
            // The trusted client only produces its next buffer once its frame
            // callbacks fire — an xdg-only sweep left the desktop window with
            // one frame forever (and most toolkits with zero frames).
            for surface in state.trusted_surfaces.iter() {
                if surface.is_alive() {
                    send_frames_surface_tree(surface, start_time.elapsed().as_millis() as u32);
                }
            }

            // Session control channel: accept new connections and drain the
            // handed-over fds, admitting each as a trusted Wayland client.
            if let Some(control) = &control_listener {
                if let Ok((conn, _)) = control.accept() {
                    let _ = conn.set_nonblocking(true);
                    tracing::info!(target: "aegis_compositor", "session control channel connected");
                    control_conns.push(conn);
                }
                control_conns.retain_mut(|conn| match recv_shell_fd(conn) {
                    Ok(Some(fd)) => {
                        let stream = unsafe { UnixStream::from_raw_fd(fd) };
                        match dh.insert_client(
                            stream,
                            Arc::new(ClientState {
                                compositor_state: Default::default(),
                                trusted: true,
                            }),
                        ) {
                            Ok(_) => {
                                tracing::info!(target: "aegis_compositor", "trusted shell client admitted (desktop connection)");
                                true
                            }
                            Err(e) => {
                                tracing::warn!(target: "aegis_compositor", "trusted client refused: {e}");
                                true
                            }
                        }
                    }
                    Ok(None) => true,
                    Err(()) => {
                        tracing::info!(target: "aegis_compositor", "session control channel closed");
                        false
                    }
                });
            }

            if let Some(stream) = listener.accept()? {
                tracing::info!("Got a client: {:?}", stream);

                let client = display
                    .handle()
                    .insert_client(stream, Arc::new(ClientState::default()))
                    .unwrap();
                clients.push(client);
            }

            display.dispatch_clients(&mut state)?;
            display.flush_clients()?;
        }

        // It is important that all events on the display have been dispatched and flushed to clients before
        // swapping buffers because this operation may block.
        backend.submit(Some(&[damage])).unwrap();
    }
}

pub fn send_frames_surface_tree(surface: &wl_surface::WlSurface, time: u32) {
    with_surface_tree_downward(
        surface,
        (),
        |_, _, &()| TraversalAction::DoChildren(()),
        |_surf, states, &()| {
            // the surface may not have any user_data if it is a subsurface and has not
            // yet been committed
            for callback in states
                .cached_state
                .get::<SurfaceAttributes>()
                .current()
                .frame_callbacks
                .drain(..)
            {
                callback.done(time);
            }
        },
        |_, _, &()| true,
    );
}

#[derive(Default)]
struct ClientState {
    compositor_state: CompositorClientState,
    /// True for connections handed over by the session through the control
    /// socket (shellconnection.cpp sendFd): the trusted shell connection the
    /// filemanager daemon uses for its desktop window. Only this connection
    /// is supposed to bind cutefish_shell_v1 — the global is advertised to
    /// every client for now (no per-client global filter in wayland-server
    /// 0.31; no untrusted clients exist on this live ISO), flagged here so
    /// the deviation is visible and the filter lands with it.
    trusted: bool,
}
impl ClientData for ClientState {
    fn initialized(&self, _client_id: ClientId) {
        tracing::info!("initialized");
    }

    fn disconnected(&self, _client_id: ClientId, _reason: DisconnectReason) {
        tracing::info!("disconnected");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn output(w: i32, h: i32) -> Rectangle<i32, smithay::utils::Logical> {
        Rectangle::new((0, 0).into(), (w, h).into())
    }

    #[test]
    fn stack_tiles_split_height_evenly() {
        let tiles = stack_layout(output(1920, 1080), 3);
        assert_eq!(tiles.len(), 3);
        assert_eq!(tiles[0].size.h, 360);
        assert_eq!(tiles[0].loc, (0, 0).into());
        assert_eq!(tiles[2].loc, (0, 720).into());
        assert_eq!(tiles[2].size.h, 360);
    }

    #[test]
    fn stack_of_none_and_one() {
        assert!(stack_layout(output(1920, 1080), 0).is_empty());
        let one = stack_layout(output(1920, 1080), 1);
        assert_eq!(one.len(), 1);
        assert_eq!(one[0].size.w, 1920);
        assert_eq!(one[0].size.h, 1080);
    }
}
