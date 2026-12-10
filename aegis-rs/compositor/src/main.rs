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
                Kind,
                solid::{SolidColorBuffer, SolidColorRenderElement},
                surface::{WaylandSurfaceRenderElement, render_elements_from_surface_tree},
                texture::{TextureBuffer, TextureRenderElement},
            },
            gles::{GlesRenderer, GlesTexture},
            utils::{draw_render_elements, on_commit_buffer_handler},
        },
        winit::{self, WinitEvent},
    },
    input::{Seat, SeatHandler, SeatState, keyboard::FilterResult},
    reexports::wayland_server::{Display, protocol::wl_seat},
    utils::{Rectangle, Serial, Size, Transform},
    wayland::{
        buffer::BufferHandler,
        compositor::{
            CompositorClientState, CompositorHandler, CompositorState, SurfaceAttributes, TraversalAction,
            with_surface_tree_downward,
        },
        fractional_scale::{FractionalScaleHandler, FractionalScaleManagerState},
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
use wayland_protocols::xdg::shell::server::xdg_toplevel;
use wayland_server::{
    Client, ListeningSocket,
    backend::{ClientData, ClientId, DisconnectReason},
    protocol::{
        wl_buffer,
        wl_surface::{self, WlSurface},
    },
};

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

impl XdgShellHandler for AegisState {
    fn xdg_shell_state(&mut self) -> &mut XdgShellState {
        &mut self.xdg_shell_state
    }

    fn new_toplevel(&mut self, surface: ToplevelSurface) {
        // Boot-test forensics: the DIAG greps in qshot.py read this line to
        // prove whether the filemanager ever creates a window at all.
        tracing::info!(target: "aegis_compositor", "client created an xdg toplevel");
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

    seat: Seat<Self>,
}

/// The upstream session contract (session/compositorprocess.cpp in
/// cutefishos/cutefish-core + cutefish-toolkit src/base/process.h):
/// cutefish-session spawns this compositor as
/// `cutefish-compositor --socket <name> --ready-fd <fd>
/// [--shell-control-socket <fd>] [--xwayland-ready-file <path>]` and waits
/// up to 15 s for ONE 'R' byte on the ready fd (handed over as descriptor 3,
/// toolkit kInheritedFd) before it starts daemons and the desktop shell.
/// No marker -> "Compositor startup timed out" -> the session tears down the
/// whole X tree (run b817fa7: EGL/GLES initialized fine, then exactly that
/// 15 s timeout). --shell-control-socket and --xwayland-ready-file are parsed
/// and ignored: this port has no private shell protocol channel or nested
/// Xwayland yet, and upstream treats a dead control channel as a warning.
pub struct SessionArgs {
    /// Name of the Wayland socket to bind (`--socket`); also re-exported as
    /// WAYLAND_DISPLAY for the shell clients.
    socket: String,
    /// Ready-pipe write end (`--ready-fd`): write 'R' once the backend and
    /// the socket are live. None when started bare (`aegis-compositor`).
    ready_fd: Option<i32>,
}

fn parse_session_args() -> SessionArgs {
    let mut args = SessionArgs {
        socket: WAYLAND_DISPLAY.to_string(),
        ready_fd: None,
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
            // Accepted for protocol compatibility; no behavior behind them yet.
            "--shell-control-socket" | "--xwayland-ready-file" => {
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
    let dh = display.handle();

    let compositor_state = CompositorState::new::<AegisState>(&dh);
    let shm_state = ShmState::new::<AegisState>(&dh, vec![]);
    let mut seat_state = SeatState::new();
    let seat = seat_state.new_wl_seat(&dh, "winit");

    let mut state = {
        AegisState {
            compositor_state,
            xdg_shell_state: XdgShellState::new::<AegisState>(&dh),
            shm_state,
            seat_state,
            data_device_state: DataDeviceState::new::<AegisState>(&dh),
            viewporter_state: ViewporterState::new::<AegisState>(&dh),
            fractional_scale_state: FractionalScaleManagerState::new::<AegisState>(&dh),
            seat,
        }
    };

    let listener = ListeningSocket::bind(&args.socket).unwrap();
    let mut clients = Vec::new();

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
                    if let Some(surface) = state.xdg_shell_state.toplevel_surfaces().first().cloned() {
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
        let damage = Rectangle::from_size(size);
        {
            let (renderer, mut framebuffer) = backend.bind().unwrap();
            let elements = state
                .xdg_shell_state
                .toplevel_surfaces()
                .iter()
                .flat_map(|surface| {
                    render_elements_from_surface_tree(
                        renderer,
                        surface.wl_surface(),
                        (0, 0),
                        1.0,
                        1.0,
                        Kind::Unspecified,
                    )
                })
                .collect::<Vec<WaylandSurfaceRenderElement<GlesRenderer>>>();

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
            draw_render_elements(&mut frame, 1.0, &elements, &[damage]).unwrap();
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
}
impl ClientData for ClientState {
    fn initialized(&self, _client_id: ClientId) {
        tracing::info!("initialized");
    }

    fn disconnected(&self, _client_id: ClientId, _reason: DisconnectReason) {
        tracing::info!("disconnected");
    }
}

smithay::delegate_dispatch2!(AegisState);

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
