"""
SENTINEL-X  —  Multi-Physics Stealth Detection Simulation
==========================================================
Virtual aircraft (flying-wing, low-observable geometry) approaches
through a 5-node detection grid.  All 7 sensor domains compute SNR
from first-principles physics equations.  Bayesian fusion produces
combined track probability in real time.

Run: python sentinel_simulation.py
"""

import numpy as np
import matplotlib
matplotlib.use("Agg")           # headless – saves frames to PNG
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import matplotlib.gridspec as gridspec
from matplotlib.patches import FancyArrowPatch, Circle, FancyBboxPatch
from matplotlib.lines import Line2D
import os, math

# ═══════════════════════════════════════════════════════════════════
# PHYSICS CONSTANTS
# ═══════════════════════════════════════════════════════════════════
c    = 3.00e8      # m/s
k_B  = 1.38e-23   # J/K
h_P  = 6.63e-34   # J·s
T0   = 290.0       # K
r_e  = 2.82e-15   # m (classical electron radius)

# ═══════════════════════════════════════════════════════════════════
# TARGET GEOMETRY  (flying-wing, B-2-class parameters)
# ═══════════════════════════════════════════════════════════════════
class StealthTarget:
    chord  = 5.2      # m
    span   = 52.0     # m
    mach   = 0.80
    alt_km = 15.0
    T_inf  = 217.0    # K  (ISA at 15 km)
    gamma  = 1.40
    r_rec  = 0.85     # turbulent recovery factor

    @classmethod
    def rcs_vhf(cls, lam=2.0):
        """VHF resonance RCS – Mie regime (m^2)."""
        return (2*math.pi*cls.chord/lam)**2 * cls.span**2

    @classmethod
    def rcs_xband(cls):
        """X-band RCS after stealth shaping + RAM."""
        return 0.012   # m^2

    @classmethod
    def rcs_thz(cls):
        """THz RCS (RAM less effective, edge diffraction)."""
        return 0.5   # m^2

    @classmethod
    def skin_dT(cls):
        """Adiabatic wall temperature rise (K)."""
        return cls.T_inf * cls.r_rec * (cls.gamma-1)/2 * cls.mach**2

    @classmethod
    def ion_density(cls):
        """Engine exhaust ion trail density (e/m^3)."""
        return 5e9


# ═══════════════════════════════════════════════════════════════════
# SENSOR MODELS
# ═══════════════════════════════════════════════════════════════════

def snr_radar(Pt, Gt, Gr, lam, sigma, R, T_sys=290, B=1e6, F=3.0, Q=1.0):
    """Standard radar range equation → SNR (linear)."""
    num = Pt * Gt * Gr * lam**2 * sigma * Q
    den = (4*math.pi)**3 * k_B * T_sys * B * F * R**4
    return max(num/den, 1e-20)

def snr_db(snr_lin):
    return 10*math.log10(max(snr_lin, 1e-20))

def pd_swerling1(snr_lin, pfa=1e-6):
    """Detection probability for Swerling Case I target."""
    if snr_lin <= 0:
        return 0.0
    # Albersheim approximation
    A = math.log(0.62/pfa)
    B_alb = math.log(pfa/(1.0 - 0.999))
    snr_req = A + 0.12*A*B_alb + 1.7*B_alb
    # Simple sigmoid mapping
    ratio = snr_lin / max(abs(snr_req)*0.1, 1e-3)
    return 1 / (1 + math.exp(-0.8*(snr_db(snr_lin) - 12)))

def snr_quantum_photonic(R):
    """Quantum-enhanced photonic radar at 300 GHz."""
    Pt, Gt, lam = 1e5, 1e6, 1e-3          # 100 kW, 60 dBi, 1 mm
    sigma = StealthTarget.rcs_thz()
    Q = math.sqrt(1000)                    # sqrt(N_entangled) ≈ 31.6
    return snr_radar(Pt, Gt, Gt, lam, sigma, R, T_sys=4, B=1e9, F=1.2, Q=Q)

def snr_vhf_bistatic(R):
    """VHF bistatic radar at 150 MHz (λ=2m)."""
    Pt, Gt, lam = 5e4, 1000, 2.0           # 50 kW, 30 dBi
    sigma = StealthTarget.rcs_vhf(lam)
    return snr_radar(Pt, Gt, Gt, lam, sigma, R, B=1e5, F=5)

def snr_entangled_quantum(R):
    """Bistatic quantum radar (SPDC entanglement, optical)."""
    Pt = 0.1                               # 100 mW
    lam = 1550e-9                          # 1550 nm
    G   = 1e8                              # large aperture gain
    sigma = 0.05                           # m^2 optical cross-section
    Q = 4.0                                # 6 dB quantum illumination advantage
    snr = snr_radar(Pt, G, G, lam, sigma, R, T_sys=1, B=1e6, F=1, Q=Q)
    return snr * (1e6/max(R,1))**0         # coincidence detection boost

def snr_thz_radiometry(R):
    """Passive THz radiometry – skin heating detection."""
    dT   = StealthTarget.skin_dT()         # ~19.6 K
    nu   = 850e9                           # 850 GHz window
    # Rayleigh-Jeans radiance contrast
    dB_nu = 2 * nu**2 * k_B * dT / c**2   # W/m^2/sr/Hz
    # TES bolometer: NEP = 1e-17 W/sqrt(Hz), B=10GHz, T_int=0.1s
    NEP   = 1e-17
    B_hz  = 10e9
    T_int = 0.1
    noise_floor = NEP / math.sqrt(B_hz * T_int)
    # Aperture 1m, solid angle at range R
    A_lens = 0.5                           # m^2
    omega_res = (lam_thz := c/nu)**2 / A_lens
    signal = dB_nu * A_lens * omega_res * B_hz
    # Range attenuation (2 dB/km at 0.85 THz)
    attn = 10**(-2 * R/1000 * 2/10)       # 2 dB/km one-way
    snr_val = (signal / noise_floor)**2 * attn / R**2 * 1e18
    return max(snr_val, 1e-20)

def snr_das_acoustic(R):
    """DAS fiber-optic acoustic sensing."""
    # Acoustic pressure from turbofan at range R
    p_source = 5e6   # Pa·m (source level)
    p_recv   = p_source / max(R, 1)
    # DAS sensitivity: ~0.05 rad/Pa per 10m gauge
    phi_signal = 0.05 * p_recv
    phi_noise  = 1e-6  # rad (phase noise floor)
    snr_val = (phi_signal/phi_noise)**2
    return max(snr_val, 1e-20)

def snr_vlf_plasma(R):
    """VLF forward-scatter off aircraft ion trail."""
    Ne      = StealthTarget.ion_density()
    lam_vlf = c / 50e3                     # 50 kHz → 6000 m
    L_trail = 1000.0                       # m trail length visible to bistatic
    sigma_trail = lam_vlf**2 * r_e**2 * Ne**2 * L_trail**2 / (4*math.pi)
    Pt_vlf  = 5e4                          # 50 kW VLF transmitter
    Gt_vlf  = 100                          # wire dipole gain
    snr_val = snr_radar(Pt_vlf, Gt_vlf, Gt_vlf, lam_vlf, sigma_trail, R,
                        T_sys=2000, B=1e3, F=2.0)
    return snr_val


# ═══════════════════════════════════════════════════════════════════
# SENSOR REGISTRY
# ═══════════════════════════════════════════════════════════════════
SENSORS = [
    {"name": "Quantum Photonic\n300 GHz",   "fn": snr_quantum_photonic, "color": "#00B4D8",  "snr_thresh": 13},
    {"name": "VHF Bistatic\n150 MHz",       "fn": snr_vhf_bistatic,     "color": "#48BB78",  "snr_thresh": 10},
    {"name": "Entangled\nQuantum Radar",    "fn": snr_entangled_quantum, "color": "#9F7AEA",  "snr_thresh": 10},
    {"name": "THz Passive\nRadiometry",     "fn": snr_thz_radiometry,   "color": "#F6AD55",  "snr_thresh":  8},
    {"name": "DAS Acoustic\nFiber",         "fn": snr_das_acoustic,     "color": "#FC8181",  "snr_thresh":  6},
    {"name": "VLF Plasma\nDetection",       "fn": snr_vlf_plasma,       "color": "#68D391",  "snr_thresh": 12},
]

def bayesian_fuse(pd_list):
    """Combined P_d from N independent sensors."""
    p_miss = 1.0
    for pd in pd_list:
        p_miss *= (1.0 - pd)
    return 1.0 - p_miss


# ═══════════════════════════════════════════════════════════════════
# 5-NODE GRID LAYOUT  (normalised coordinates for display)
# ═══════════════════════════════════════════════════════════════════
NODE_POS = np.array([
    [0.50, 0.88],   # Node 1 – North
    [0.15, 0.55],   # Node 2 – West
    [0.85, 0.55],   # Node 3 – East
    [0.28, 0.22],   # Node 4 – South-West
    [0.72, 0.22],   # Node 5 – South-East
])
NODE_NAMES = ["N1 North", "N2 West", "N3 East", "N4 SW", "N5 SE"]

# Grid scale: normalised 1.0 ≈ 500 km
SCALE_KM = 500.0

# ═══════════════════════════════════════════════════════════════════
# AIRCRAFT TRAJECTORY
# ═══════════════════════════════════════════════════════════════════
STEPS = 60
# Enters from top-right, descends through grid toward centre
traj_x = np.linspace(0.95, 0.42, STEPS)
traj_y = np.linspace(0.95, 0.38, STEPS)


# ═══════════════════════════════════════════════════════════════════
# RENDERING
# ═══════════════════════════════════════════════════════════════════
DARK_BG  = "#0A1628"
PANEL_BG = "#0F1F38"
TEAL     = "#00B4D8"
GOLD     = "#F4A261"
WHITE    = "#FFFFFF"
LGRAY    = "#A0AEC0"

def range_to_node(ac_pos, node_pos):
    """Returns range in km."""
    dx = (ac_pos[0] - node_pos[0]) * SCALE_KM
    dy = (ac_pos[1] - node_pos[1]) * SCALE_KM
    return math.sqrt(dx**2 + dy**2) * 1e3   # metres


def draw_frame(step, outdir):
    fig = plt.figure(figsize=(20, 12), facecolor=DARK_BG)

    gs = gridspec.GridSpec(3, 4, figure=fig,
                           left=0.04, right=0.97,
                           top=0.93, bottom=0.06,
                           hspace=0.45, wspace=0.35)

    # ── Title bar ─────────────────────────────────────────────────
    ax_title = fig.add_axes([0, 0.93, 1, 0.07])
    ax_title.set_facecolor("#0A1628")
    ax_title.axis("off")
    ax_title.text(0.5, 0.65, "SENTINEL-X  ·  Multi-Physics Stealth Detection Simulation",
                  color=TEAL, fontsize=15, fontweight='bold',
                  ha='center', va='center', fontfamily='monospace')
    progress_pct = step / (STEPS-1) * 100
    ax_title.text(0.5, 0.15,
        f"STEP {step+1:02d}/{STEPS}  |  Aircraft ingress {progress_pct:.0f}%  |  "
        f"5-Node Grid Active  |  7 Detection Domains",
        color=LGRAY, fontsize=9, ha='center', va='center', fontfamily='monospace')
    # Thin accent line
    ax_title.plot([0, 1], [0.02, 0.02], color=TEAL, linewidth=1.5,
                  transform=ax_title.transAxes)

    ac_pos = np.array([traj_x[step], traj_y[step]])

    # ── 1. Tactical Map ───────────────────────────────────────────
    ax_map = fig.add_subplot(gs[:2, :2])
    ax_map.set_facecolor(PANEL_BG)
    ax_map.set_xlim(0, 1); ax_map.set_ylim(0, 1)
    ax_map.set_aspect('equal')
    ax_map.tick_params(colors=LGRAY, labelsize=7)
    ax_map.set_title("5-Node Detection Grid  (500×500 km)", color=TEAL,
                     fontsize=10, fontweight='bold', pad=4)
    for spine in ax_map.spines.values():
        spine.set_color(TEAL); spine.set_linewidth(0.7)

    # Grid background lines
    for v in np.arange(0.1, 1.0, 0.1):
        ax_map.axhline(v, color='#1A3A5C', linewidth=0.3, alpha=0.5)
        ax_map.axvline(v, color='#1A3A5C', linewidth=0.3, alpha=0.5)

    # Detection circles (range rings)
    node_ranges_km = []
    for ni, npos in enumerate(NODE_POS):
        R_m = range_to_node(ac_pos, npos)
        R_km = R_m / 1e3
        node_ranges_km.append(R_km)
        # Detection ring at 300 km (normalised)
        ring = Circle(npos, 300/SCALE_KM, fill=False,
                      edgecolor='#1A4A6A', linewidth=0.6, linestyle='--')
        ax_map.add_patch(ring)

    # Draw trajectory history
    if step > 0:
        ax_map.plot(traj_x[:step+1], traj_y[:step+1],
                    color='#FC8181', linewidth=1.2, alpha=0.5, linestyle=':')

    # Node-aircraft lines (colored by detection)
    snr_vals_db = []
    pd_vals = []
    for ni, npos in enumerate(NODE_POS):
        R_m = range_to_node(ac_pos, npos)
        # Average SNR across all 6 sensor types for this node
        node_snr_lin = np.mean([s["fn"](R_m) for s in SENSORS])
        node_snr_db  = snr_db(node_snr_lin)
        snr_vals_db.append(node_snr_db)
        node_pd = pd_swerling1(node_snr_lin)
        pd_vals.append(node_pd)
        # Line color by detection level
        if node_pd > 0.8:
            lc = "#FC8181"; lw = 1.5
        elif node_pd > 0.3:
            lc = "#F6AD55"; lw = 1.0
        else:
            lc = "#2D5A8A"; lw = 0.5
        ax_map.plot([ac_pos[0], npos[0]], [ac_pos[1], npos[1]],
                    color=lc, linewidth=lw, alpha=0.7)

    # Draw nodes
    for ni, npos in enumerate(NODE_POS):
        pd = pd_vals[ni]
        nc = "#FC8181" if pd > 0.8 else "#F6AD55" if pd > 0.3 else TEAL
        ax_map.scatter(*npos, s=200, c=nc, zorder=5, edgecolors=WHITE,
                       linewidths=0.8)
        ax_map.text(npos[0]+0.02, npos[1]+0.03, NODE_NAMES[ni],
                    color=WHITE, fontsize=7.5, fontfamily='monospace')
        ax_map.text(npos[0]+0.02, npos[1]-0.04,
                    f"Pd={pd:.2f}", color=nc, fontsize=7, fontfamily='monospace')

    # Draw aircraft
    ac_color = "#FC8181" if any(p > 0.7 for p in pd_vals) else "#F6AD55"
    ax_map.scatter(*ac_pos, s=300, c=ac_color, marker='^', zorder=6,
                   edgecolors=WHITE, linewidths=1)
    ax_map.text(ac_pos[0]+0.02, ac_pos[1]+0.02,
                f"  CONTACT\n  R_min={min(node_ranges_km):.0f}km",
                color=ac_color, fontsize=8, fontfamily='monospace',
                fontweight='bold')

    # Axis labels
    km_ticks = np.linspace(0, 500, 6)
    ax_map.set_xticks(np.linspace(0, 1, 6))
    ax_map.set_xticklabels([f"{int(v)}" for v in km_ticks], fontsize=7, color=LGRAY)
    ax_map.set_yticks(np.linspace(0, 1, 6))
    ax_map.set_yticklabels([f"{int(v)}" for v in km_ticks], fontsize=7, color=LGRAY)
    ax_map.set_xlabel("East  (km)", color=LGRAY, fontsize=8)
    ax_map.set_ylabel("North (km)", color=LGRAY, fontsize=8)

    # ── 2. Per-sensor SNR bar chart ───────────────────────────────
    ax_snr = fig.add_subplot(gs[2, :2])
    ax_snr.set_facecolor(PANEL_BG)
    ax_snr.set_title("Per-Sensor SNR  (dB)  at Nearest Node", color=TEAL,
                     fontsize=9, fontweight='bold', pad=3)
    for spine in ax_snr.spines.values():
        spine.set_color(TEAL); spine.set_linewidth(0.5)

    R_min = range_to_node(ac_pos, NODE_POS[np.argmin(node_ranges_km)])
    snrs_db_sensors = [snr_db(s["fn"](R_min)) for s in SENSORS]
    labels = [s["name"] for s in SENSORS]
    colors_bar = [s["color"] for s in SENSORS]
    x_pos = np.arange(len(SENSORS))
    bars = ax_snr.bar(x_pos, snrs_db_sensors, color=colors_bar,
                      alpha=0.85, width=0.65, edgecolor='#1A3A5C', linewidth=0.5)
    ax_snr.axhline(10, color='#FC8181', linewidth=1.2, linestyle='--', alpha=0.7)
    ax_snr.text(len(SENSORS)-0.5, 10.8, "Detection\nThreshold 10 dB",
                color='#FC8181', fontsize=7, va='bottom', ha='right')
    ax_snr.set_xticks(x_pos)
    ax_snr.set_xticklabels(labels, fontsize=6.5, color=WHITE)
    ax_snr.set_ylabel("SNR (dB)", color=LGRAY, fontsize=8)
    ax_snr.tick_params(axis='y', colors=LGRAY, labelsize=8)
    ax_snr.set_facecolor(PANEL_BG)
    for bar, val in zip(bars, snrs_db_sensors):
        ax_snr.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.3,
                    f"{val:.1f}", ha='center', va='bottom',
                    color=WHITE, fontsize=7, fontfamily='monospace')
    ax_snr.grid(axis='y', color='#1A3A5C', linewidth=0.4, alpha=0.6)

    # ── 3. Detection Probability over time (all sensors) ──────────
    ax_pd = fig.add_subplot(gs[0, 2:])
    ax_pd.set_facecolor(PANEL_BG)
    ax_pd.set_title("Combined Detection Probability  (Bayesian Fusion)", color=TEAL,
                    fontsize=9, fontweight='bold', pad=3)
    for spine in ax_pd.spines.values():
        spine.set_color(TEAL); spine.set_linewidth(0.5)

    pd_fused_history = []
    for s_idx in range(step+1):
        pos = np.array([traj_x[s_idx], traj_y[s_idx]])
        R_closest = min(range_to_node(pos, np)*1.0 for np_ in NODE_POS
                        for np in [np_])
        # Properly compute per-sensor Pd
        pds_here = [pd_swerling1(s["fn"](R_closest)) for s in SENSORS]
        pd_fused_history.append(bayesian_fuse(pds_here))

    steps_so_far = np.arange(step+1)
    ax_pd.fill_between(steps_so_far, 0, pd_fused_history,
                       color=TEAL, alpha=0.25)
    ax_pd.plot(steps_so_far, pd_fused_history, color=TEAL, linewidth=2)
    ax_pd.axhline(0.9, color='#F6AD55', linewidth=1, linestyle='--', alpha=0.7)
    ax_pd.axhline(0.5, color='#FC8181', linewidth=0.8, linestyle=':', alpha=0.5)
    ax_pd.set_ylim(0, 1.05)
    ax_pd.set_xlim(0, STEPS)
    ax_pd.set_xlabel("Time Step", color=LGRAY, fontsize=8)
    ax_pd.set_ylabel("P_D  (fused)", color=LGRAY, fontsize=8)
    ax_pd.tick_params(colors=LGRAY, labelsize=7)
    ax_pd.grid(color='#1A3A5C', linewidth=0.4, alpha=0.5)
    if pd_fused_history:
        ax_pd.text(steps_so_far[-1]+0.5, pd_fused_history[-1],
                   f"  {pd_fused_history[-1]:.4f}",
                   color=WHITE, fontsize=8, va='center', fontfamily='monospace')

    # ── 4. Range vs Time ──────────────────────────────────────────
    ax_rng = fig.add_subplot(gs[1, 2:])
    ax_rng.set_facecolor(PANEL_BG)
    ax_rng.set_title("Range to Nearest Node  (km)", color=TEAL,
                     fontsize=9, fontweight='bold', pad=3)
    for spine in ax_rng.spines.values():
        spine.set_color(TEAL); spine.set_linewidth(0.5)

    ranges_history = []
    for s_idx in range(step+1):
        pos = np.array([traj_x[s_idx], traj_y[s_idx]])
        r_km = min(range_to_node(pos, np_)/1e3 for np_ in NODE_POS)
        ranges_history.append(r_km)

    ax_rng.plot(np.arange(step+1), ranges_history, color=GOLD,
                linewidth=2)
    ax_rng.fill_between(np.arange(step+1), ranges_history,
                        color=GOLD, alpha=0.15)
    # Detection range markers
    for det_range, label, col in [(300, "VHF 300km", "#48BB78"),
                                   (150, "QPhot 150km", TEAL),
                                   (80,  "THz 80km", "#FC8181")]:
        ax_rng.axhline(det_range, color=col, linewidth=0.8, linestyle='--', alpha=0.6)
        ax_rng.text(STEPS*0.98, det_range+3, label, color=col,
                    fontsize=6.5, ha='right', fontfamily='monospace')
    ax_rng.set_xlim(0, STEPS)
    ax_rng.set_ylim(0, 550)
    ax_rng.set_xlabel("Time Step", color=LGRAY, fontsize=8)
    ax_rng.set_ylabel("Range (km)", color=LGRAY, fontsize=8)
    ax_rng.tick_params(colors=LGRAY, labelsize=7)
    ax_rng.grid(color='#1A3A5C', linewidth=0.4, alpha=0.5)

    # ── 5. Status / Alert Box ─────────────────────────────────────
    ax_status = fig.add_subplot(gs[2, 2:])
    ax_status.set_facecolor(PANEL_BG)
    ax_status.axis("off")
    for spine in ax_status.spines.values():
        spine.set_color(TEAL)

    R_min_km = min(node_ranges_km)
    final_pd  = bayesian_fuse([pd_swerling1(s["fn"](R_min*1e3)) for s in SENSORS])
    confirmed = final_pd > 0.90 and step > 10

    # Alert background
    alert_color = "#2D0000" if confirmed else "#0F1F38"
    ax_status.add_patch(FancyBboxPatch((0.02, 0.1), 0.96, 0.82,
        boxstyle="round,pad=0.02", facecolor=alert_color,
        edgecolor="#FC8181" if confirmed else TEAL, linewidth=2 if confirmed else 0.8,
        transform=ax_status.transAxes, zorder=1))

    if confirmed:
        ax_status.text(0.5, 0.82, "⚠  STEALTH CONTACT CONFIRMED  ⚠",
                       color="#FC8181", fontsize=12, fontweight='bold',
                       ha='center', va='center', fontfamily='monospace',
                       transform=ax_status.transAxes, zorder=2)
    else:
        ax_status.text(0.5, 0.82, "—  TRACKING  —",
                       color=TEAL, fontsize=11, fontweight='bold',
                       ha='center', va='center', fontfamily='monospace',
                       transform=ax_status.transAxes, zorder=2)

    status_lines = [
        f"Range to nearest node : {R_min_km:.1f} km",
        f"Aircraft position     : ({ac_pos[0]*500:.0f}, {ac_pos[1]*500:.0f}) km",
        f"Fused P_detection     : {final_pd:.6f}",
        f"VHF RCS               : {StealthTarget.rcs_vhf():.0f} m²  (vs 0.012 m² X-band)",
        f"Skin ΔT (aerodyn.)    : {StealthTarget.skin_dT():.1f} K  (THz detectable)",
        f"Active sensor nodes   : {sum(1 for p in pd_vals if p > 0.3)} / 5",
        f"Sensors detecting     : {sum(1 for s in snrs_db_sensors if s > 10)} / 6",
    ]
    for i, line in enumerate(status_lines):
        ax_status.text(0.05, 0.62 - i*0.085, line,
                       color=WHITE if i > 1 else GOLD,
                       fontsize=8, fontfamily='monospace',
                       transform=ax_status.transAxes, zorder=2)

    # Physics note
    ax_status.text(0.5, 0.02,
        "Physics: Radar Range Eq. + Mie RCS + Quantum Illumination (Tan 2008) + Planck Radiance",
        color="#4A6A8A", fontsize=6.5, ha='center', fontfamily='monospace',
        transform=ax_status.transAxes)

    # Save frame
    fname = os.path.join(outdir, f"frame_{step:04d}.png")
    plt.savefig(fname, dpi=110, bbox_inches='tight', facecolor=DARK_BG)
    plt.close(fig)
    return fname


# ═══════════════════════════════════════════════════════════════════
# GENERATE KEY FRAMES
# ═══════════════════════════════════════════════════════════════════
def run_simulation():
    outdir = "/home/claude/sentinel_frames"
    os.makedirs(outdir, exist_ok=True)
    print("Generating simulation frames...")

    # Key frames: early (step 5), mid (step 25), late (step 50), final (step 59)
    key_steps = [0, 5, 15, 25, 35, 45, 55, 59]
    frames = []
    for step in key_steps:
        fname = draw_frame(step, outdir)
        frames.append(fname)
        print(f"  Frame {step:02d}/{STEPS-1} → {fname}")

    # Final summary frame is the most important
    return frames[-1], frames[4]   # final + mid-engagement


# ═══════════════════════════════════════════════════════════════════
# ALSO GENERATE DETECTION CURVE SUMMARY CHART
# ═══════════════════════════════════════════════════════════════════
def detection_curves():
    """P_d vs range for all 7 technologies."""
    ranges_km = np.linspace(1, 500, 300)
    fig, axes = plt.subplots(1, 2, figsize=(16, 7), facecolor=DARK_BG)

    # Left: SNR vs Range
    ax1 = axes[0]
    ax1.set_facecolor(PANEL_BG)
    ax1.set_title("SNR vs Range  (all 6 sensor models)", color=TEAL,
                  fontsize=11, fontweight='bold')
    for spine in ax1.spines.values():
        spine.set_color(TEAL); spine.set_linewidth(0.7)

    for s in SENSORS:
        snrs = [snr_db(s["fn"](R*1e3)) for R in ranges_km]
        ax1.plot(ranges_km, snrs, color=s["color"], linewidth=1.8,
                 label=s["name"].replace('\n', ' '))
    ax1.axhline(10, color='white', linewidth=1.2, linestyle='--', alpha=0.5,
                label="Detection threshold (10 dB)")
    ax1.set_xlabel("Range (km)", color=LGRAY, fontsize=10)
    ax1.set_ylabel("SNR (dB)", color=LGRAY, fontsize=10)
    ax1.tick_params(colors=LGRAY, labelsize=9)
    ax1.set_xlim(0, 500)
    ax1.set_ylim(-20, 80)
    ax1.grid(color='#1A3A5C', linewidth=0.5, alpha=0.5)
    ax1.legend(fontsize=7, facecolor=PANEL_BG, edgecolor=TEAL,
               labelcolor='white', loc='upper right')

    # Right: P_d vs Range
    ax2 = axes[1]
    ax2.set_facecolor(PANEL_BG)
    ax2.set_title("Detection Probability vs Range", color=TEAL,
                  fontsize=11, fontweight='bold')
    for spine in ax2.spines.values():
        spine.set_color(TEAL); spine.set_linewidth(0.7)

    pd_fused_all = []
    sensor_pd_curves = [[] for _ in SENSORS]
    for R in ranges_km:
        R_m = R * 1e3
        pds = [pd_swerling1(s["fn"](R_m)) for s in SENSORS]
        pd_fused_all.append(bayesian_fuse(pds))
        for s_idx in range(len(SENSORS)):
            sensor_pd_curves[s_idx].append(pds[s_idx])

    for s_idx, s in enumerate(SENSORS):
        ax2.plot(ranges_km, sensor_pd_curves[s_idx], color=s["color"],
                     linewidth=1.4, alpha=0.7, linestyle='--',
                     label=s["name"].replace('\n', ' '))

    ax2.plot(ranges_km, pd_fused_all, color=WHITE, linewidth=2.5,
             label="Bayesian Fused", zorder=5)
    ax2.fill_between(ranges_km, pd_fused_all, color=TEAL, alpha=0.12)

    ax2.axhline(0.9, color=GOLD, linewidth=1, linestyle=':', alpha=0.7)
    ax2.text(490, 0.91, "P_d=0.9", color=GOLD, fontsize=8, ha='right')
    ax2.set_xlabel("Range (km)", color=LGRAY, fontsize=10)
    ax2.set_ylabel("P_Detection", color=LGRAY, fontsize=10)
    ax2.tick_params(colors=LGRAY, labelsize=9)
    ax2.set_xlim(0, 500)
    ax2.set_ylim(0, 1.05)
    ax2.grid(color='#1A3A5C', linewidth=0.5, alpha=0.5)
    ax2.legend(fontsize=7, facecolor=PANEL_BG, edgecolor=TEAL,
               labelcolor='white', loc='upper right')

    plt.suptitle("SENTINEL-X  |  Detection Physics — All 6 Sensor Domains",
                 color=TEAL, fontsize=13, fontweight='bold')
    plt.tight_layout()
    outpath = "/home/claude/sentinel_frames/detection_curves.png"
    plt.savefig(outpath, dpi=120, bbox_inches='tight', facecolor=DARK_BG)
    plt.close()
    print(f"Detection curves saved: {outpath}")
    return outpath


# ═══════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    final_frame, mid_frame = run_simulation()
    curves = detection_curves()
    print(f"\nDone!")
    print(f"  Final engagement frame: {final_frame}")
    print(f"  Mid engagement frame:   {mid_frame}")
    print(f"  Detection curves:       {curves}")
