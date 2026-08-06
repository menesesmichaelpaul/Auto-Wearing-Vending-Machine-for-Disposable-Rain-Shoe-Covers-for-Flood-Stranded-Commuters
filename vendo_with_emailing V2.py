import base64
import os
import re
import time
import threading
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from enum import Enum
from functools import lru_cache
from io import BytesIO
from typing import Optional

import serial
import requests
from PIL import Image, ImageDraw, ImageFont, ImageTk
import tkinter as tk

ASSETS = r"C:\Users\micha\Downloads\vendo_assets"
COIN_ASSET_PATHS = {
    100:  os.path.join(ASSETS, "1 coin.png"),
    500:  os.path.join(ASSETS, "5 coin.png"),
    1000: os.path.join(ASSETS, "10 coin.png"),
    2000: os.path.join(ASSETS, "20 coin.png"),
}
BILL_20_ASSET_PATH   = os.path.join(ASSETS, "20 bill.jpg")
GCASH_LOGO_PATH      = os.path.join(ASSETS, "gcash.png")
MAYA_LOGO_PATH       = os.path.join(ASSETS, "maya.jpg")

_asset_cache: dict = {}
_resized_cache: dict = {}

def _load_asset(path: str) -> Optional[Image.Image]:
    if path in _asset_cache:
        return _asset_cache[path]
    try:
        img = Image.open(path).convert("RGBA")
        _asset_cache[path] = img
        return img
    except Exception as e:
        print(f"[ASSET] Could not load {path!r}: {e}")
        _asset_cache[path] = None
        return None


def _paste_asset(canvas: Image.Image, path: str,
                 x: int, y: int, w: int, h: int,
                 maintain_aspect: bool = True) -> bool:
    src = _load_asset(path)
    if src is None:
        return False

    cache_key = (path, w, h, maintain_aspect)
    resized = _resized_cache.get(cache_key)
    if resized is None:
        if maintain_aspect:
            tmp = src.copy()
            tmp.thumbnail((w, h), Image.LANCZOS)
            resized = tmp
        else:
            resized = src.resize((w, h), Image.LANCZOS)
        _resized_cache[cache_key] = resized
    if maintain_aspect:
        off_x = x + (w - resized.width)  // 2
        off_y = y + (h - resized.height) // 2
    else:
        off_x, off_y = x, y

    if resized.mode == "RGBA":
        canvas.paste(resized, (off_x, off_y), resized)
    else:
        canvas.paste(resized, (off_x, off_y))
    return True

from paymongo_config import get_paymongo_secret_key, PAYMONGO_API_BASE

SERIAL_PORT     = "COM3"
SERIAL_BAUDRATE = 9600

ARDUINO_READY_TIMEOUT  = 30.0
ARDUINO_RECONNECT_SECS = 5.0
ARDUINO_HEARTBEAT_SECS = 10.0

PAYMENT_TARGET_COIN = 2000
PAYMENT_TARGET_BILL = 2000
PAYMENT_AMOUNT_QR   = 2000
COIN_VALID_VALUES   = frozenset({100, 500, 1000, 2000})
BILL_VALID_VALUES   = frozenset({2000})

EXACT_WARN_THRESHOLD = 1000
COIN_LOAD_SECS          = 5
COIN_SESSION_SECS       = 300
BILL_LOAD_SECS          = 5
BILL_SESSION_SECS       = 120
FOOT_DISPENSE_TIMEOUT   = 180.0
FOOT_WEAR_TIMEOUT       = 120.0
SUCCESS_SPLASH_SECS     = 1.2
HOME_STOCK_POLL_SECS    = 3.0
PRE_RIGHT_POLL_SECS     = 3.0
QR_EXPIRY_SECONDS       = 120
QR_CHECK_INTERVAL       = 3
QR_PAYMENT_TIMEOUT      = 120
QR_GENERATE_TIMEOUT     = 30.0
NO_INTERNET_TIMEOUT     = 5.0

INTERNET_CHECK_URLS     = [
    "https://clients3.google.com/generate_204",
    "https://www.gstatic.com/generate_204",
]
INTERNET_CHECK_TIMEOUT  = 3

REF_W, REF_H    = 800, 480
TK_REFRESH_MS   = 80
LOOP_SLEEP      = 0.10

WHITE      = (255, 255, 255)
DARK       = (13,  27,  42)
BLUE       = (21,  101, 192)
BLUE2      = (25,  118, 210)
LIGHT_BLUE = (176, 224, 230)
GREEN      = (46,  125,  50)
GREEN2     = (67,  160,  71)
ORANGE     = (255, 152,   0)
GOLD       = (255, 193,   7)
RED        = (198,  40,  40)
RED_LT     = (255, 235, 238)
GRAY       = (96,  125, 139)
GRAY2      = (176, 190, 197)
GRAY_LT    = (236, 239, 241)
YELLOW     = (255, 235,  59)
TEAL       = (0,   150, 136)
PURPLE     = (103,  58, 183)
PURPLE2    = (126,  87, 194)
BLACK      = (0,     0,   0)

MAINT_BG      = (28,  12,   0)
MAINT_ACC     = (255, 140,   0)
MAINT_ACC2    = (230, 100,   0)
MAINT_BORDER  = (200,  80,   0)
MAINT_TEXT_HI = (255, 210, 100)
MAINT_TEXT_LO = (200, 155,  80)
MAINT_CARD_BG = (45,  22,   0)

GMAIL_SENDER        = os.environ.get("GMAIL_SENDER",        "rscvendo@gmail.com")
GMAIL_APP_PASSWORD  = os.environ.get("GMAIL_APP_PASSWORD",  "mjha xxdj ergv mfha")
GMAIL_RECIPIENTS_RAW= os.environ.get("GMAIL_RECIPIENTS",    "menesesmichaelpaul.stem@gmail.com")
GMAIL_RECIPIENTS    = [r.strip() for r in GMAIL_RECIPIENTS_RAW.split(",") if r.strip()]
GMAIL_MACHINE_ID    = os.environ.get("GMAIL_MACHINE_ID",    "RSC-V1")

GMAIL_COOLDOWN_SECS = 300


class State(Enum):
    INIT         = 0
    HOME         = 1
    COIN_LOADING = 2
    COIN         = 3
    BILL_LOADING = 4
    BILL         = 5
    SUCCESS      = 6
    DISPENSING   = 7
    STOCK_EMPTY  = 8
    JAMMED       = 9
    GENERATING   = 10
    QR_SCREEN    = 11
    NO_INTERNET  = 12
    MAINTENANCE  = 13


_FONT_SEARCH = [
    "arial.ttf", "Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]

@lru_cache(maxsize=32)          # smaller; Pi RAM is precious
def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in _FONT_SEARCH:
        try:
            return ImageFont.truetype(path, max(8, size))
        except Exception:
            pass
    return ImageFont.load_default()


_O = (0, 0)

def _tw(draw, text, fnt) -> int:
    b = draw.textbbox(_O, text, font=fnt); return b[2] - b[0]
def _th(draw, text, fnt) -> int:
    b = draw.textbbox(_O, text, font=fnt); return b[3] - b[1]
def _parse_coin(raw: str) -> Optional[int]:
    try:
        v = int(raw.split(":")[1])
        return v if v in COIN_VALID_VALUES else None
    except (IndexError, ValueError):
        return None
def _parse_bill(raw: str) -> Optional[int]:
    try:
        v = int(raw.split(":")[1])
        return v if v in BILL_VALID_VALUES else None
    except (IndexError, ValueError):
        return None

class AlertMailer:
    ALERT_JAM         = "jam"
    ALERT_STOCK       = "stock"
    ALERT_MAINTENANCE = "maintenance"

    def __init__(self):
        self._lock        = threading.Lock()
        self._last_sent: dict[str, float] = {}

    def notify_jammed(self, dispense_stage: int = 0):
        self._fire(self.ALERT_JAM, dispense_stage=dispense_stage)

    def notify_stock_empty(self, mid_dispense: bool = False):
        self._fire(self.ALERT_STOCK, mid_dispense=mid_dispense)

    def notify_maintenance(self, reason: str = ""):
        self._fire(self.ALERT_MAINTENANCE, reason=reason)

    def _fire(self, alert_type: str, **ctx):
        now = time.time()
        with self._lock:
            last = self._last_sent.get(alert_type, 0.0)
            if now - last < GMAIL_COOLDOWN_SECS:
                remaining = int(GMAIL_COOLDOWN_SECS - (now - last))
                print(f"[MAIL] {alert_type} alert suppressed — cooldown {remaining}s remaining")
                return
            self._last_sent[alert_type] = now

        subject, html_body = self._build_message(alert_type, **ctx)
        t = threading.Thread(
            target=self._send_gmail,
            args=(subject, html_body),
            daemon=True,
            name=f"mail_{alert_type}",
        )
        t.start()

    def _build_message(self, alert_type: str, **ctx) -> tuple[str, str]:
        ts  = time.strftime("%Y-%m-%d %I:%M:%S %p")
        mid = GMAIL_MACHINE_ID

        def _wrap(accent: str, dot_color: str, title: str,
                  badge_text: str, status_html: str,
                  action_html: str, subject: str) -> tuple[str, str]:
            html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>{subject}</title>
</head>
<body style="margin:0;padding:0;background:#f4f4f4;font-family:Arial,Helvetica,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#f4f4f4;padding:24px 0;">
  <tr><td align="center">
    <table width="560" cellpadding="0" cellspacing="0"
           style="background:#ffffff;border-radius:8px;overflow:hidden;
                  box-shadow:0 2px 8px rgba(0,0,0,.12);max-width:560px;width:100%;">
      <tr>
        <td style="background:{accent};padding:22px 28px 18px;">
          <table cellpadding="0" cellspacing="0" width="100%">
            <tr>
              <td style="vertical-align:middle;padding-right:12px;width:18px;">
                <div style="width:14px;height:14px;border-radius:50%;
                            background:{dot_color};
                            border:2px solid rgba(255,255,255,.6);
                            display:inline-block;"></div>
              </td>
              <td>
                <span style="color:#ffffff;font-size:18px;font-weight:700;
                             line-height:1.3;">{title}</span>
              </td>
            </tr>
            <tr>
              <td colspan="2" style="padding-top:6px;">
                <span style="color:rgba(255,255,255,.82);font-size:12px;">
                  Machine ID: <strong style="color:#fff;">{mid}</strong>
                  &nbsp;|&nbsp; {ts}
                </span>
              </td>
            </tr>
          </table>
        </td>
      </tr>
      <tr>
        <td style="padding:24px 28px 8px;">
          <div style="display:inline-block;background:{accent};
                      color:#ffffff;font-size:11px;font-weight:700;
                      letter-spacing:.8px;padding:4px 10px;
                      border-radius:4px;margin-bottom:18px;">
            {badge_text}
          </div>
          <table width="100%" cellpadding="0" cellspacing="0"
                 style="border-left:4px solid {accent};
                        background:#fafafa;
                        border-radius:0 6px 6px 0;
                        margin-bottom:18px;">
            <tr><td style="padding:14px 16px;font-size:13.5px;
                           color:#333;line-height:1.7;">
              {status_html}
            </td></tr>
          </table>
          <table width="100%" cellpadding="0" cellspacing="0"
                 style="background:{accent};border-radius:6px;
                        margin-bottom:24px;">
            <tr><td style="padding:14px 16px;font-size:13.5px;
                           color:#ffffff;line-height:1.6;">
              {action_html}
            </td></tr>
          </table>
        </td>
      </tr>
      <tr>
        <td style="border-top:1px solid #e8e8e8;padding:14px 28px;
                   background:#fafafa;">
          <span style="color:#aaa;font-size:11px;">
            This is an automated alert from RSC Vendo &mdash;
            Rain Shoe Cover Dispenser. Do not reply to this email.
          </span>
        </td>
      </tr>
    </table>
  </td></tr>
</table>
</body>
</html>"""
            return subject, html

        if alert_type == self.ALERT_JAM:
            stage = ctx.get("dispense_stage", 0)
            subject = f"[{mid}] SHOE COVER JAMMED — Action Required"
            status_html = (
                f"<strong>Status:</strong> A shoe cover jammed during dispensing "
                f"and did not reach the slot.<br>"
                f"<strong>Effect:</strong> Dispensing has been suspended until the jam is cleared.<br>"
                f"<strong>Dispense stage at jam:</strong> {stage}<br>"
                f"<strong>Likely causes:</strong> Cover misaligned in the iris wheel; "
                f"suction failed mid-cycle; obstruction in the dispensing path."
            )
            action_html = (
                "<strong>Required action:</strong> Open the machine door, "
                "manually clear the jammed cover from the dispensing path. "
                "The IR sensor will auto-detect when cleared and the machine "
                "will reinitialise automatically."
            )
            return _wrap(
                accent="#c0392b", dot_color="#ff6b6b",
                title="Shoe Cover Jammed — Action Required",
                badge_text="COVER JAMMED",
                status_html=status_html,
                action_html=action_html,
                subject=subject,
            )

        elif alert_type == self.ALERT_STOCK:
            mid_dispense = ctx.get("mid_dispense", False)
            subject = f"[{mid}] STOCK EMPTY — Refill Needed"
            if mid_dispense:
                effect_line = (
                    "The machine is holding after the left cover was dispensed. "
                    "It will resume dispensing the right cover once stock is refilled."
                )
            else:
                effect_line = (
                    "Dispensing has been suspended until the machine is refilled."
                )
            status_html = (
                f"<strong>Status:</strong> The IR sensor did not detect a shoe cover "
                f"in the iris/suction wheel.<br>"
                f"<strong>Effect:</strong> {effect_line}<br>"
                f"<strong>Likely causes:</strong> Shoe cover stack is empty or near-empty; "
                f"suction mechanism failed to pick up a cover; cover jam at the suction inlet."
            )
            action_html = (
                "<strong>Required action:</strong> Open the machine door, inspect the shoe cover "
                "stack and iris wheel, and reload covers or clear any jam."
            )
            return _wrap(
                accent="#c0392b", dot_color="#ff6b6b",
                title="No Shoe Cover Detected in Iris Wheel",
                badge_text="COVER NOT DETECTED",
                status_html=status_html,
                action_html=action_html,
                subject=subject,
            )

        else:
            reason = ctx.get("reason", "Unknown")
            subject = f"[{mid}] MAINTENANCE MODE — Arduino Disconnected"
            status_html = (
                f"<strong>Status:</strong> The Arduino controller is not responding "
                f"on <code>{SERIAL_PORT}</code>.<br>"
                f"<strong>Effect:</strong> All payment options are suspended. "
                f"The machine is halted until the Arduino reconnects.<br>"
                f"<strong>Reason:</strong> {reason}"
            )
            action_html = (
                "<strong>Required action:</strong> Check the USB cable between the "
                "Raspberry Pi and Arduino. Verify the Arduino is powered on. "
                "The machine will auto-recover once <code>ARDUINO_READY</code> is received."
            )
            return _wrap(
                accent="#e67e00", dot_color="#ffb347",
                title="Maintenance Mode — Arduino Disconnected",
                badge_text="CONTROLLER OFFLINE",
                status_html=status_html,
                action_html=action_html,
                subject=subject,
            )

    def _send_gmail(self, subject: str, html_body: str):
        if not GMAIL_RECIPIENTS:
            print("[MAIL] No recipients configured — skipping send.")
            return

        msg = MIMEMultipart("alternative")
        msg["From"]    = GMAIL_SENDER
        msg["To"]      = ", ".join(GMAIL_RECIPIENTS)
        msg["Subject"] = subject
        msg.attach(MIMEText(html_body, "html"))

        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
                server.login(GMAIL_SENDER, GMAIL_APP_PASSWORD)
                server.sendmail(GMAIL_SENDER, GMAIL_RECIPIENTS, msg.as_string())
            print(f"[MAIL] Alert sent → {GMAIL_RECIPIENTS}  |  Subject: {subject!r}")
        except smtplib.SMTPAuthenticationError:
            print("[MAIL] ERROR: Gmail authentication failed — check GMAIL_APP_PASSWORD.")
        except smtplib.SMTPException as e:
            print(f"[MAIL] SMTP error: {e}")
        except Exception as e:
            print(f"[MAIL] Unexpected send error: {e}")


class VendoApp:
    def __init__(self):
        self.state   = State.INIT
        self.running = True

        self._mailer = AlertMailer()

        self._serial: Optional[serial.Serial] = None
        self._serial_lock = threading.Lock()
        self._open_serial()
        threading.Thread(target=self._serial_reader, daemon=True, name="serial").start()

        self._arduino_connected      = False
        self._arduino_ready          = False
        self._maintenance_reason     = ""
        self._maintenance_start      = 0.0
        self._last_reconnect_attempt = 0.0
        self._pre_maint_state        = State.HOME
        self._serial_open_time       = 0.0

        self._reinit_running         = False
        self._reinit_lock            = threading.Lock()

        self._init_acks     = [False, False, False]
        self._init_step     = 0

        self._reinit_in_progress = False
        self._reinit_acks        = [False, False, False]
        self._reinit_step        = 0

        self._coin_lock          = threading.Lock()
        self._coin_credit        = 0
        self._coin_active        = False
        self._coin_payment_ready = False
        self._coin_load_start    = 0.0
        self._coin_session_start = 0.0
        self._coin_inserts: list[int] = []

        self._bill_lock          = threading.Lock()
        self._bill_credit        = 0
        self._bill_active        = False
        self._bill_payment_ready = False
        self._bill_load_start    = 0.0
        self._bill_session_start = 0.0

        self._show_exact_warning    = False
        self._exact_warning_shown   = False
        self._exact_popup_rendered  = False

        self._show_timeout_warning  = False
        self._timeout_warning_shown = False
        self._timeout_popup_rendered = False

        self._dispense_stage  = 0
        self._dispense_method = ""
        self._stage_start     = 0.0
        self._success_start   = 0.0
        self._lfoot_done = self._rfoot_done = False
        self._lwear_done = self._rwear_done = False
        self._operation_done  = False
        self._left_op_done    = False

        self._jam_detected = False
        self._jam_cleared  = False

        self._stock_status        = None
        self._stock_check_pending = False
        self._last_stock_poll     = 0.0

        self._intent_id      = ""
        self._qr_image: Optional[Image.Image] = None
        self._qr_start_time  = 0.0
        self._qr_poll_active = False
        self._qr_accepted    = False
        self._cancelling     = False
        self._generating_start = 0.0

        self._show_qr_timeout_warning = False
        self._qr_timeout_warning_shown = False
        self._qr_timeout_popup_rendered = False

        self._qr_resized: Optional[Image.Image] = None
        self._qr_resized_src: tuple = (-1, -1)

        self._payment_lock   = threading.Lock()
        self._qr_button_lock = threading.Lock()
        self._qr_button_busy = False

        self._inet_known_online: Optional[bool] = None
        self._inet_check_lock = threading.Lock()
        self._no_internet_start = 0.0

        self._dirty        = True
        self._click_zones  = []
        self._photo        = None
        self._render_frame: Optional[Image.Image] = None
        self._display_frame: Optional[Image.Image] = None

        self.root = tk.Tk()
        self.root.title("Shoe Cover Vendo")
        self.root.attributes("-fullscreen", True)
        self.root.configure(bg="black")
        self.root.update_idletasks()

        self.SW = self.root.winfo_screenwidth()
        self.SH = self.root.winfo_screenheight()
        self.SX = self.SW / REF_W
        self.SY = self.SH / REF_H
        self.S  = min(self.SX, self.SY)

        self.canvas = tk.Canvas(self.root, width=self.SW, height=self.SH,
                                bg="black", highlightthickness=0)
        self.canvas.pack()
        self._img_id = self.canvas.create_image(0, 0, anchor="nw")
        self.canvas.bind("<ButtonPress-1>", self._on_click)
        self.root.bind("<Escape>", lambda _: self._quit())
        self.canvas.config(cursor="none")
        self._precompute_scales()

        threading.Thread(target=self._machine_loop, daemon=True, name="machine").start()
        threading.Thread(target=self._internet_monitor, daemon=True, name="inet").start()
        threading.Thread(target=self._arduino_watchdog, daemon=True, name="ard_watchdog").start()
        self.root.after(TK_REFRESH_MS, self._tk_refresh)
        self.root.mainloop()

    def _precompute_scales(self):
        self._topbar_h    = int(52 * self.SY)
        self._footer_h    = int(36 * self.SY)
        self._pad_18      = int(18 * self.SX)
        self._u14         = int(14 * self.S)
        self._u8          = int(8  * self.S)
        self._u12         = int(12 * self.S)

    def _x(self, v): return int(v * self.SX)
    def _y(self, v): return int(v * self.SY)
    def _u(self, v): return int(v * self.S)
    def _f(self, v): return _font(int(v * self.S))

    def _new_canvas(self, bg=WHITE):
        img = Image.new("RGB", (self.SW, self.SH), bg)
        return img, ImageDraw.Draw(img)

    def _show(self, img):
        self._render_frame = img
        self._dirty = False

    def _mark_dirty(self):
        self._dirty = True

    def _set_zones(self, zones):
        self._click_zones = zones

    def _on_click(self, event):
        pad = self._u14
        for (x, y, w, h, cb) in self._click_zones:
            if (x - pad) <= event.x <= (x + w + pad) and \
               (y - pad) <= event.y <= (y + h + pad):
                self.root.after(60, cb)
                return

    def _tk_refresh(self):
        frame = self._render_frame
        if frame is not None and frame is not self._display_frame:
            photo = ImageTk.PhotoImage(frame)
            self._photo = photo
            self.canvas.itemconfig(self._img_id, image=photo)
            self._display_frame = frame
        if self.running:
            self.root.after(TK_REFRESH_MS, self._tk_refresh)

    def _quit(self):
        self.running = False
        self._close_serial()
        self.root.quit()

    def _rr(self, draw, x, y, w, h, r, fill, outline=None, outline_w=1):
        draw.rectangle([x + r, y, x + w - r, y + h], fill=fill)
        draw.rectangle([x, y + r, x + w, y + h - r], fill=fill)
        for ex, ey in [(x, y), (x + w - 2*r, y),
                       (x, y + h - 2*r), (x + w - 2*r, y + h - 2*r)]:
            draw.ellipse([ex, ey, ex + 2*r, ey + 2*r], fill=fill)
        if outline:
            draw.rounded_rectangle([x, y, x + w, y + h],
                                   radius=r, outline=outline, width=outline_w)

    def _center(self, draw, text, fnt, color, y_px):
        x = (self.SW - _tw(draw, text, fnt)) // 2
        draw.text((x, y_px), text, font=fnt, fill=color)

    def _center_in(self, draw, x, y, w, h, text, fnt, color):
        tx = x + (w - _tw(draw, text, fnt)) // 2
        ty = y + (h - _th(draw, text, fnt)) // 2
        draw.text((tx, ty), text, font=fnt, fill=color)

    def _topbar(self, img, draw, subtitle="", bar_color=BLUE) -> int:
        h = self._topbar_h
        draw.rectangle([0, 0, self.SW, h], fill=bar_color)
        f = self._f(28)
        ty = (h - _th(draw, "RAIN SHOE COVER", f)) // 2
        draw.text((self._x(18), ty), "RAIN SHOE COVER", font=f, fill=WHITE)
        if subtitle:
            fs = self._f(15)
            sw = _tw(draw, subtitle, fs)
            draw.text((self.SW - self._x(18) - sw,
                       (h - _th(draw, subtitle, fs)) // 2),
                      subtitle, font=fs, fill=LIGHT_BLUE)
        return h

    def _footer(self, draw, left="", right=""):
        fy = self.SH - self._footer_h
        draw.rectangle([0, fy, self.SW, self.SH], fill=(8, 14, 24))
        draw.line([(0, fy), (self.SW, fy)], fill=(40, 55, 75), width=1)
        f   = self._f(13)
        fh  = _th(draw, "A", f)
        fy2 = fy + (self._footer_h - fh) // 2
        if left:
            draw.text((self._pad_18, fy2), left, font=f, fill=GRAY2)
        if right:
            draw.text((self.SW - self._pad_18 - _tw(draw, right, f), fy2),
                      right, font=f, fill=GRAY2)
        return fy

    def _progress_bar(self, draw, x, y, w, h, frac, bg=GRAY_LT, fg=GREEN):
        frac = max(0.0, min(1.0, frac))
        r  = self._u8
        self._rr(draw, x, y, w, h, r, bg)
        fw = max(0, int((w - 2) * frac))
        if fw > 2 * r:
            draw.rectangle([x + r, y + 1, x + fw - r, y + h - 1], fill=fg)
            draw.rectangle([x + 1, y + r, x + fw, y + h - r], fill=fg)
            for ex, ey in [(x+1, y+1), (x+fw-2*r, y+1),
                           (x+1, y+h-2*r-1), (x+fw-2*r, y+h-2*r-1)]:
                draw.ellipse([ex, ey, ex+2*r, ey+2*r], fill=fg)
        elif fw > 0:
            draw.rectangle([x + 1, y + 1, x + fw, y + h - 1], fill=fg)

    def _open_serial(self) -> bool:
        try:
            s = serial.Serial(SERIAL_PORT, SERIAL_BAUDRATE, timeout=1)
            with self._serial_lock:
                self._serial = s
            self._serial_open_time = time.time()
            self._arduino_connected = True
            print(f"[UART] Opened {SERIAL_PORT}")
            return True
        except Exception as e:
            print(f"[UART] Open failed: {e}")
            self._arduino_connected = False
            return False

    def _close_serial(self):
        with self._serial_lock:
            s = self._serial
            self._serial = None
        if s:
            try: s.close()
            except: pass

    def _send(self, cmd: str):
        with self._serial_lock:
            s = self._serial
        if s and s.is_open:
            try:
                s.write((cmd + "\n").encode())
                print(f"[TX] {cmd}")
            except Exception as e:
                print(f"[TX error] {e}")
                self._on_arduino_disconnected("Serial write failed")

    def _serial_reader(self):
        while self.running:
            with self._serial_lock:
                s = self._serial
            if not s or not s.is_open:
                time.sleep(0.2)
                continue
            try:
                raw = s.readline()
                if not raw:
                    continue
                line = raw.decode(errors="ignore").strip()
                if line:
                    print(f"[RX] {line}")
                    self._handle_rx(line)
            except serial.SerialException as e:
                print(f"[RX] Serial error (disconnect?): {e}")
                self._on_arduino_disconnected(f"Serial read error: {e}")
                time.sleep(0.5)
            except Exception as e:
                print(f"[RX error] {e}")
                time.sleep(0.2)

    def _handle_rx(self, line: str):
        u = line.upper()

        if u == "ARDUINO_READY":
            self._arduino_ready     = True
            self._arduino_connected = True
            if self.state == State.MAINTENANCE:
                self._on_arduino_recovered()
            self._mark_dirty()

        elif u == "IRIS_OK":
            self._init_acks[0] = True
            if self._reinit_in_progress: self._reinit_acks[0] = True
            self._mark_dirty()
        elif u == "STEPPER_OK":
            self._init_acks[1] = True
            if self._reinit_in_progress: self._reinit_acks[1] = True
            self._mark_dirty()
        elif u == "COINBILL_OK":
            self._init_acks[2] = True
            if self._reinit_in_progress: self._reinit_acks[2] = True
            self._mark_dirty()

        elif u == "PRODUCT_AVAILABLE":
            self._stock_status        = True
            self._stock_check_pending = False
            self._mark_dirty()

        elif u == "REFILL_PRODUCT":
            self._stock_status        = False
            self._stock_check_pending = False
            self._mark_dirty()

        elif u == "DISPENSE_SHOE_COVER_AND_FOOT_NOT_DETECTED":
            if self.state == State.DISPENSING:
                self._jam_detected = True
                self._mark_dirty()

        elif u == "DISPENSE_SHOE_COVER_AND_FOOT_DETECTED":
            if self.state == State.JAMMED:
                self._jam_cleared = True
                self._mark_dirty()

        elif u.startswith("COIN:"):
            if self.state == State.COIN and self._coin_active:
                value = _parse_coin(u)
                if value is None:
                    return
                with self._coin_lock:
                    self._coin_credit += value
                    self._coin_inserts.append(value)
                    total = self._coin_credit
                remaining = PAYMENT_TARGET_COIN - total
                if 0 < remaining <= EXACT_WARN_THRESHOLD and not self._exact_warning_shown:
                    self._show_exact_warning   = True
                    self._exact_warning_shown  = True
                    self._exact_popup_rendered = False
                self._mark_dirty()
                if total >= PAYMENT_TARGET_COIN:
                    self._coin_payment_ready = True

        elif u.startswith("BILL:"):
            if self.state == State.BILL and self._bill_active:
                value = _parse_bill(u)
                if value is None:
                    return
                with self._bill_lock:
                    self._bill_credit += value
                    total = self._bill_credit
                self._mark_dirty()
                if total >= PAYMENT_TARGET_BILL:
                    self._bill_payment_ready = True

        elif u == "LFOOT_DONE":         self._lfoot_done = True;     self._mark_dirty()
        elif u == "LWEAR_DONE":         self._lwear_done = True;     self._mark_dirty()
        elif u == "RFOOT_DONE":         self._rfoot_done = True;     self._mark_dirty()
        elif u == "RWEAR_DONE":         self._rwear_done = True;     self._mark_dirty()
        elif u == "OPERATION_DONE":     self._operation_done = True; self._mark_dirty()
        elif u == "LEFT_OPERATION_DONE":
            self._left_op_done = True
            self._mark_dirty()

    def _on_arduino_disconnected(self, reason: str = ""):
        if self.state == State.MAINTENANCE:
            return
        print(f"[MAINT] Arduino disconnected: {reason}")
        self._maintenance_reason = reason or "Arduino not responding"
        self._maintenance_start  = time.time()
        self._pre_maint_state    = self.state
        self._arduino_ready      = False
        self._arduino_connected  = False
        self._abort_active_sessions()
        if self._intent_id:
            intent = self._intent_id
            self._intent_id      = ""
            self._qr_poll_active = False
            self._qr_image       = None
            self._qr_resized     = None
            threading.Thread(
                target=lambda: self._cancel_intent(intent),
                daemon=True,
            ).start()
        self.state = State.MAINTENANCE
        self._mark_dirty()
        self._mailer.notify_maintenance(reason=self._maintenance_reason)

    def _abort_active_sessions(self):
        with self._coin_lock:
            self._coin_credit        = 0
            self._coin_active        = False
            self._coin_payment_ready = False
            self._coin_inserts       = []
        with self._bill_lock:
            self._bill_credit        = 0
            self._bill_active        = False
            self._bill_payment_ready = False
        self._show_exact_warning     = False
        self._exact_warning_shown    = False
        self._exact_popup_rendered   = False
        self._show_timeout_warning   = False
        self._timeout_warning_shown  = False
        self._timeout_popup_rendered = False
        self._qr_button_busy         = False
        self._cancelling             = False
        self._show_qr_timeout_warning = False
        self._qr_timeout_warning_shown = False
        self._qr_timeout_popup_rendered = False

    def _on_arduino_recovered(self):
        with self._reinit_lock:
            if self._reinit_running:
                print("[MAINT] Reinit already in progress — ignoring duplicate ARDUINO_READY")
                return
            self._reinit_running = True
        print("[MAINT] Arduino recovered — launching reinit")
        threading.Thread(
            target=self._run_maintenance_reinit,
            daemon=True,
            name="maint_reinit",
        ).start()

    def _arduino_watchdog(self):
        time.sleep(3.0)
        while self.running:
            now = time.time()
            if (self._arduino_connected
                    and not self._arduino_ready
                    and self.state not in (State.MAINTENANCE,)
                    and (now - self._serial_open_time) > ARDUINO_READY_TIMEOUT):
                self._on_arduino_disconnected(
                    f"ARDUINO_READY not received within {ARDUINO_READY_TIMEOUT:.0f}s of serial open"
                )
            if self.state == State.MAINTENANCE:
                if now - self._last_reconnect_attempt >= ARDUINO_RECONNECT_SECS:
                    self._last_reconnect_attempt = now
                    print("[MAINT] Attempting serial reconnect...")
                    with self._serial_lock:
                        s = self._serial
                        self._serial = None
                    if s:
                        try: s.close()
                        except: pass
                    if self._open_serial():
                        print("[MAINT] Serial reopened — waiting for ARDUINO_READY")
                    else:
                        print("[MAINT] Reconnect failed — will retry")
            time.sleep(1.0)

    def _run_maintenance_reinit(self):
        try:
            self._init_acks = [False, False, False]
            self._init_step = 0
            self._mark_dirty()
            self._send("START_INIT")

            for i in range(len(self._init_acks)):
                self._init_step = i
                self._mark_dirty()
                deadline = time.time() + 30.0
                while not self._init_acks[i] and self.running:
                    if time.time() > deadline:
                        reason = f"Reinit step {i} timed out after reconnect"
                        print(f"[MAINT] {reason} — staying in maintenance")
                        self._maintenance_reason = reason
                        self._mark_dirty()
                        return
                    if self.state != State.MAINTENANCE:
                        return
                    time.sleep(0.1)

            self._init_step = len(self._init_acks)
            self._mark_dirty()
            time.sleep(0.6)

            if self.running and self.state == State.MAINTENANCE:
                self._poll_stock()
                self.state = State.HOME
                self._mark_dirty()
                print("[MAINT] Maintenance resolved — returned to HOME")

        finally:
            with self._reinit_lock:
                self._reinit_running = False

    def _check_internet(self) -> bool:
        found = threading.Event()
        def _try(url):
            try:
                r = requests.get(url, timeout=INTERNET_CHECK_TIMEOUT)
                if r.status_code in (200, 204):
                    found.set()
            except Exception:
                pass
        threads = [threading.Thread(target=_try, args=(url,), daemon=True)
                   for url in INTERNET_CHECK_URLS]
        for t in threads: t.start()
        found.wait(timeout=INTERNET_CHECK_TIMEOUT + 1.0)
        for t in threads: t.join(timeout=0.1)
        return found.is_set()

    def _internet_monitor(self):
        time.sleep(3.0)
        while self.running:
            online = self._check_internet()
            with self._inet_check_lock:
                self._inet_known_online = online
            time.sleep(8.0)

    def _poll_stock(self):
        if not self._stock_check_pending:
            self._stock_check_pending = True
            self._last_stock_poll     = time.time()
            self._send("CHECK_PRODUCT")

    def _stock_poll_due(self, interval: float) -> bool:
        return time.time() - self._last_stock_poll >= interval

    def _pm_headers(self):
        key   = get_paymongo_secret_key()
        token = base64.b64encode(f"{key}:".encode()).decode()
        return {"Authorization": f"Basic {token}", "Content-Type": "application/json"}

    def _create_intent(self) -> Optional[str]:
        try:
            r = requests.post(
                f"{PAYMONGO_API_BASE}/payment_intents",
                headers=self._pm_headers(),
                json={"data": {"attributes": {
                    "amount": PAYMENT_AMOUNT_QR,
                    "currency": "PHP",
                    "payment_method_allowed": ["qrph"],
                    "capture_type": "automatic",
                    "description": "Vendo Machine QR Payment",
                }}},
                timeout=15,
            )
            if r.status_code == 200:
                return r.json()["data"]["id"]
            print(f"[PM] create_intent {r.status_code}: {r.text[:200]}")
        except Exception as e:
            print(f"[PM] create_intent: {e}")
        return None

    def _create_method(self) -> Optional[str]:
        try:
            r = requests.post(
                f"{PAYMONGO_API_BASE}/payment_methods",
                headers=self._pm_headers(),
                json={"data": {"attributes": {"type": "qrph"}}},
                timeout=15,
            )
            if r.status_code == 200:
                return r.json()["data"]["id"]
            print(f"[PM] create_method {r.status_code}: {r.text[:200]}")
        except Exception as e:
            print(f"[PM] create_method: {e}")
        return None

    def _attach_method(self, intent_id: str, method_id: str) -> Optional[dict]:
        try:
            r = requests.post(
                f"{PAYMONGO_API_BASE}/payment_intents/{intent_id}/attach",
                headers=self._pm_headers(),
                json={"data": {"attributes": {"payment_method": method_id}}},
                timeout=15,
            )
            if r.status_code == 200:
                data = r.json()
                na   = data["data"]["attributes"]["next_action"]
                return {
                    "intent_id":    data["data"]["id"],
                    "qr_image_url": na["code"]["image_url"],
                }
            print(f"[PM] attach {r.status_code}: {r.text[:200]}")
        except Exception as e:
            print(f"[PM] attach: {e}")
        return None

    def _cancel_intent(self, intent_id: str) -> bool:
        if not intent_id:
            return False
        try:
            r = requests.post(
                f"{PAYMONGO_API_BASE}/payment_intents/{intent_id}/cancel",
                headers=self._pm_headers(), timeout=10,
            )
            return r.status_code in (200, 404)
        except Exception as e:
            print(f"[PM] cancel: {e}")
        return False

    def _poll_intent(self, intent_id: str) -> bool:
        try:
            r = requests.get(
                f"{PAYMONGO_API_BASE}/payment_intents/{intent_id}",
                headers=self._pm_headers(), timeout=10,
            )
            if r.status_code == 200:
                attrs = r.json()["data"]["attributes"]
                return attrs["status"] == "succeeded" or bool(attrs.get("payments"))
        except Exception as e:
            print(f"[PM] poll: {e}")
        return False

    @staticmethod
    def _decode_qr_image(image_url: str) -> Optional[Image.Image]:
        try:
            if image_url.startswith("data:image"):
                raw = base64.b64decode(image_url.split(",")[1])
                return Image.open(BytesIO(raw)).convert("RGB")
            else:
                r = requests.get(image_url, timeout=15)
                r.raise_for_status()
                return Image.open(BytesIO(r.content)).convert("RGB")
        except Exception as e:
            print(f"[QR] decode: {e}")
        return None

    def _on_qr_selected(self):
        if self.state == State.MAINTENANCE:
            return
        try:
            get_paymongo_secret_key()
        except Exception:
            self._show_qr_config_error()
            return
        with self._qr_button_lock:
            if self._qr_button_busy:
                return
            self._qr_button_busy = True
        with self._inet_check_lock:
            cached_online = self._inet_known_online
        if cached_online is False:
            with self._qr_button_lock:
                self._qr_button_busy = False
            self._no_internet_start = time.time()
            self.state = State.NO_INTERNET
            self._mark_dirty()
        else:
            threading.Thread(target=self._generate_and_show,
                             daemon=True, name="qr_gen").start()

    def _show_qr_config_error(self):
        img, draw = self._new_canvas((30, 10, 10))
        self._topbar(img, draw, subtitle="QR PAYMENT", bar_color=(140, 20, 20))
        self._center(draw, "QR Payment Not Configured", self._f(28), WHITE, self._y(120))
        self._center(draw, "PAYMONGO_SECRET_KEY is missing.", self._f(18),
                     (220, 160, 160), self._y(170))
        self._center(draw, "Set it with:  export PAYMONGO_SECRET_KEY=sk_live_...",
                     self._f(14), GRAY2, self._y(212))
        self._center(draw, "You can still pay using Coin or Bill Acceptor.",
                     self._f(16), ORANGE, self._y(260))
        self._center(draw, "Returning to home in 4s...", self._f(14), GRAY2, self._y(300))
        self._footer(draw, left="Use Coin or Bill Acceptor instead")
        self._show(img)
        self._set_zones([])
        def _back():
            time.sleep(4.0)
            if self.running:
                self.state = State.HOME
                self._mark_dirty()
        threading.Thread(target=_back, daemon=True).start()

    def _generate_and_show(self):
        self._qr_accepted    = False
        self._cancelling     = False
        self._qr_resized     = None
        self._qr_resized_src = (-1, -1)
        self._qr_poll_active = False
        self._generating_start = time.time()
        self.state = State.GENERATING
        self._mark_dirty()

        def _release():
            with self._qr_button_lock:
                self._qr_button_busy = False

        def _fail(msg):
            _release()
            print(f"[QR] Failed: {msg}")
            self.state = State.HOME
            self._mark_dirty()

        online = self._check_internet()
        with self._inet_check_lock:
            self._inet_known_online = online
        if not online:
            _release()
            self._no_internet_start = time.time()
            self.state = State.NO_INTERNET
            self._mark_dirty()
            return

        if self._cancelling or not self.running:
            _release(); return

        results = {}
        def _do_intent(): results["intent"] = self._create_intent()
        def _do_method(): results["method"] = self._create_method()

        t1 = threading.Thread(target=_do_intent, daemon=True)
        t2 = threading.Thread(target=_do_method, daemon=True)
        t1.start(); t2.start()
        deadline = time.time() + 20.0
        t1.join(timeout=max(0, deadline - time.time()))
        t2.join(timeout=max(0, deadline - time.time()))

        if self._cancelling or not self.running:
            if results.get("intent"):
                self._cancel_intent(results["intent"])
            _release(); return

        intent_id = results.get("intent")
        method_id = results.get("method")

        if not intent_id:
            _fail("Could not create payment intent"); return
        if not method_id:
            self._cancel_intent(intent_id)
            _fail("Could not create payment method"); return

        if self._cancelling or not self.running:
            self._cancel_intent(intent_id)
            _release(); return

        qr_data = self._attach_method(intent_id, method_id)
        if self._cancelling or not self.running:
            self._cancel_intent(intent_id)
            _release(); return
        if not qr_data:
            self._cancel_intent(intent_id)
            _fail("Could not attach payment method"); return

        qr_image = self._decode_qr_image(qr_data["qr_image_url"])
        if self._cancelling or not self.running:
            self._cancel_intent(intent_id)
            _release(); return
        if not qr_image:
            self._cancel_intent(intent_id)
            _fail("Could not decode QR image"); return

        self._intent_id     = qr_data["intent_id"]
        self._qr_image      = qr_image
        self._qr_start_time = time.time()
        self.state = State.QR_SCREEN
        self._mark_dirty()
        self._send("QR_CODE_MODE")
        _release()

        self._qr_poll_active = True
        threading.Thread(target=self._qr_poll_thread,
                         daemon=True, name="qr_poll").start()

    def _qr_poll_thread(self):
        first = True
        while self.running and self._qr_poll_active:
            if first:
                first = False
            else:
                time.sleep(QR_CHECK_INTERVAL)
            if not self.running or not self._qr_poll_active:
                break
            if self._cancelling or not self._intent_id:
                break
            if time.time() - self._qr_start_time >= QR_PAYMENT_TIMEOUT:
                self._handle_qr_back()
                break
            if self._poll_intent(self._intent_id):
                with self._payment_lock:
                    self._qr_accepted = True
                self._qr_poll_active = False
                self._start_dispensing(method="GCash / Maya")
                break

    def _handle_qr_back(self):
        with self._payment_lock:
            if self._cancelling or self._qr_accepted:
                return
            self._cancelling = True
            intent = self._intent_id
            self._intent_id  = ""
            self._qr_image   = None
        self._qr_resized     = None
        self._qr_resized_src = (-1, -1)
        self._qr_poll_active = False
        self._show_qr_timeout_warning = False
        self._qr_timeout_warning_shown = False
        self._qr_timeout_popup_rendered = False
        self._send("DISABLE_QR_CODE_MODE")
        with self._qr_button_lock:
            self._qr_button_busy = False
        self.state = State.HOME
        self._mark_dirty()
        threading.Thread(target=lambda: (
            self._cancel_intent(intent),
            setattr(self, "_cancelling", False),
            setattr(self, "_qr_accepted", False),
        ), daemon=True).start()

    def _on_start_coin(self):
        if self.state == State.MAINTENANCE:
            return
        if self._stock_status is False:
            self.state = State.STOCK_EMPTY
            self._mark_dirty()
            return
        with self._coin_lock:
            self._coin_credit  = 0
            self._coin_inserts = []
        self._show_exact_warning     = False
        self._exact_warning_shown    = False
        self._exact_popup_rendered   = False
        self._show_timeout_warning   = False
        self._timeout_warning_shown  = False
        self._timeout_popup_rendered = False
        self._coin_active           = False
        self._coin_payment_ready    = False
        self._coin_load_start       = time.time()
        self._send("COIN_MODE")
        self.state = State.COIN_LOADING
        self._mark_dirty()

    def _on_start_bill(self):
        if self.state == State.MAINTENANCE:
            return
        if self._stock_status is False:
            self.state = State.STOCK_EMPTY
            self._mark_dirty()
            return
        with self._bill_lock:
            self._bill_credit = 0
        self._show_timeout_warning   = False
        self._timeout_warning_shown  = False
        self._timeout_popup_rendered = False
        self._bill_active           = False
        self._bill_payment_ready    = False
        self._bill_load_start       = time.time()
        self._send("BILL_MODE")
        self.state = State.BILL_LOADING
        self._mark_dirty()

    def _on_dismiss_warning(self):
        self._show_exact_warning   = False
        self._exact_popup_rendered = False
        self._mark_dirty()

    def _on_dismiss_timeout_warning(self):
        self._show_timeout_warning   = False
        self._timeout_popup_rendered = False
        self._mark_dirty()

    def _on_dismiss_qr_timeout_warning(self):
        self._show_qr_timeout_warning = False
        self._qr_timeout_popup_rendered = False
        self._mark_dirty()

    def _start_dispensing(self, method: str = ""):
        self._dispense_method = method
        self._dispense_stage  = 0
        self._success_start   = time.time()
        self._lfoot_done = self._rfoot_done = False
        self._lwear_done = self._rwear_done = False
        self._operation_done = False
        self._left_op_done   = False
        self.state = State.SUCCESS
        self._mark_dirty()

    def _run_init(self):
        deadline = time.time() + ARDUINO_READY_TIMEOUT + 5.0
        while self.running and not self._arduino_ready:
            if time.time() > deadline:
                time.sleep(1.0)
                continue
            time.sleep(0.1)
        if not self.running:
            return
        self._send("START_INIT")
        for i in range(len(self._init_acks)):
            self._init_step = i
            self._mark_dirty()
            while not self._init_acks[i] and self.running:
                if self.state == State.MAINTENANCE:
                    return
                time.sleep(0.1)
        self._init_step = len(self._init_acks)
        time.sleep(0.6)
        if self.running and self.state != State.MAINTENANCE:
            self._poll_stock()
            self.state = State.HOME
            self._mark_dirty()

    def _run_reinit_after_jam(self):
        self._reinit_in_progress = True
        self._reinit_acks        = [False, False, False]
        self._reinit_step        = 0
        self._send("START_INIT")
        for i in range(len(self._reinit_acks)):
            self._reinit_step = i
            self._mark_dirty()
            while not self._reinit_acks[i] and self.running:
                if self.state == State.MAINTENANCE:
                    self._reinit_in_progress = False
                    return
                time.sleep(0.1)
        self._reinit_step        = len(self._reinit_acks)
        self._reinit_in_progress = False
        time.sleep(0.6)
        if self.running and self.state != State.MAINTENANCE:
            self._poll_stock()
            self.state = State.HOME
            self._mark_dirty()

    def _screen_init(self):
        img, draw = self._new_canvas((10, 20, 10))
        self._center(draw, "RAIN SHOE COVER", self._f(40), GREEN, self._y(50))
        self._center(draw, "System Initializing...", self._f(20),
                     (120, 200, 120), self._y(108))
        steps   = ["Iris Mechanism", "Stepper Motors", "Coin/Bill Reader"]
        start_y = self._y(165)
        for i, (name, done) in enumerate(zip(steps, self._init_acks)):
            if done:                       symbol, col = "OK", GREEN
            elif i == self._init_step:     symbol, col = "...", ORANGE
            else:                          symbol, col = "--", GRAY
            self._center(draw, f"{symbol}  {name}", self._f(18), col,
                         start_y + i * self._y(40))
        self._show(img)
        self._set_zones([])

    def _screen_home(self):
        img, draw = self._new_canvas(WHITE)
        W, H  = self.SW, self.SH
        tb_h  = self._topbar(img, draw)

        draw.text((self._x(20), tb_h + self._y(12)),
                  "₱20.00", font=self._f(44), fill=DARK)
        draw.text((self._x(20), tb_h + self._y(66)),
                  "per pair  *  EXACT AMOUNT ONLY  *  NO CHANGE GIVEN",
                  font=self._f(12), fill=GRAY)

        body_top = tb_h + self._y(92)
        foot_y   = self._footer(draw,
                                left="Touch a card to begin",
                                right="₱20.00 per pair")
        body_h   = foot_y - body_top - self._y(8)

        gap    = self._x(12)
        pad    = self._x(16)
        card_w = (W - pad * 2 - gap * 2) // 3
        card_h = body_h
        card_r = self._u12
        bm     = self._u14

        xs = [pad + i * (card_w + gap) for i in range(3)]

        cx0 = xs[0]
        self._rr(draw, cx0, body_top, card_w, card_h, card_r, DARK,
                 outline=ORANGE, outline_w=max(3, self._u(3)))

        coin_img_size = self._u(38)
        coin_gap      = self._u(6)
        grid_cols     = 2
        grid_rows     = 2
        grid_w        = grid_cols * coin_img_size + (grid_cols - 1) * coin_gap
        grid_h        = grid_rows * coin_img_size + (grid_rows - 1) * coin_gap
        grid_x        = cx0 + (card_w - grid_w) // 2
        grid_y        = body_top + self._y(8)

        for idx, denom in enumerate((100, 500, 1000, 2000)):
            row = idx // grid_cols
            col = idx % grid_cols
            ix  = grid_x + col * (coin_img_size + coin_gap)
            iy  = grid_y + row * (coin_img_size + coin_gap)
            ok  = _paste_asset(img, COIN_ASSET_PATHS[denom],
                               ix, iy, coin_img_size, coin_img_size)
            if not ok:
                draw.ellipse([ix, iy, ix + coin_img_size, iy + coin_img_size],
                             fill=GOLD)
                lbl = {100:"1", 500:"5", 1000:"10", 2000:"20"}[denom]
                self._center_in(draw, ix, iy, coin_img_size, coin_img_size,
                                lbl, self._f(14), DARK)

        label_y = grid_y + grid_h + self._u(4)
        self._center_in(draw, cx0, label_y, card_w, self._y(30),
                        "COIN SLOT", self._f(20), WHITE)
        self._center_in(draw, cx0, label_y + self._y(30), card_w, self._y(22),
                        "₱1  ₱5  ₱10  ₱20", self._f(13), GRAY2)

        bx0 = cx0 + bm; bw0 = card_w - bm * 2
        by0 = body_top + card_h - self._y(56); bh0 = self._y(44)
        self._rr(draw, bx0, by0, bw0, bh0, self._u8, ORANGE)
        self._center_in(draw, bx0, by0, bw0, bh0, "INSERT COIN", self._f(17), WHITE)

        cx1 = xs[1]
        self._rr(draw, cx1, body_top, card_w, card_h, card_r, (20, 45, 20),
                 outline=GREEN2, outline_w=max(3, self._u(3)))

        bill_img_w = self._x(120); bill_img_h = self._y(68)
        bill_img_x = cx1 + (card_w - bill_img_w) // 2
        bill_img_y = body_top + self._y(12)
        ok = _paste_asset(img, BILL_20_ASSET_PATH,
                          bill_img_x, bill_img_y, bill_img_w, bill_img_h)
        if not ok:
            self._rr(draw, bill_img_x, bill_img_y, bill_img_w, bill_img_h,
                     self._u(6), (30, 100, 30))
            self._center_in(draw, bill_img_x, bill_img_y, bill_img_w, bill_img_h,
                            "₱20", self._f(24), GREEN)

        lbl1_y = bill_img_y + bill_img_h + self._u(4)
        self._center_in(draw, cx1, lbl1_y, card_w, self._y(30),
                        "BILL ACCEPTOR", self._f(19), WHITE)
        self._center_in(draw, cx1, lbl1_y + self._y(30), card_w, self._y(22),
                        "₱20 bill only", self._f(13), (160, 220, 160))
        self._center_in(draw, cx1, lbl1_y + self._y(52), card_w, self._y(20),
                        "Paper bill only", self._f(12), GRAY2)

        bx1 = cx1 + bm; bw1 = card_w - bm * 2
        by1 = body_top + card_h - self._y(56); bh1 = self._y(44)
        self._rr(draw, bx1, by1, bw1, bh1, self._u8, GREEN2)
        self._center_in(draw, bx1, by1, bw1, bh1, "INSERT BILL", self._f(17), WHITE)

        cx2 = xs[2]
        self._rr(draw, cx2, body_top, card_w, card_h, card_r, (25, 35, 65),
                 outline=BLUE2, outline_w=max(3, self._u(3)))

        logo_h    = self._y(52); logo_w = self._x(72); logo_gap = self._x(10)
        logos_total_w = logo_w * 2 + logo_gap
        logo_x0   = cx2 + (card_w - logos_total_w) // 2
        logo_y0   = body_top + self._y(10)

        gc_ok = _paste_asset(img, GCASH_LOGO_PATH,
                             logo_x0, logo_y0, logo_w, logo_h)
        if not gc_ok:
            self._rr(draw, logo_x0, logo_y0, logo_w, logo_h, self._u(6), BLUE2)
            self._center_in(draw, logo_x0, logo_y0, logo_w, logo_h,
                            "GCash", self._f(12), WHITE)

        maya_ok = _paste_asset(img, MAYA_LOGO_PATH,
                               logo_x0 + logo_w + logo_gap, logo_y0, logo_w, logo_h)
        if not maya_ok:
            self._rr(draw, logo_x0 + logo_w + logo_gap, logo_y0, logo_w, logo_h,
                     self._u(6), (0, 160, 80))
            self._center_in(draw, logo_x0 + logo_w + logo_gap, logo_y0, logo_w, logo_h,
                            "Maya", self._f(12), WHITE)

        lbl2_y = logo_y0 + logo_h + self._u(4)
        self._center_in(draw, cx2, lbl2_y, card_w, self._y(30),
                        "QR CODE", self._f(21), WHITE)
        self._center_in(draw, cx2, lbl2_y + self._y(30), card_w, self._y(22),
                        "GCash   Maya", self._f(14), LIGHT_BLUE)
        self._center_in(draw, cx2, lbl2_y + self._y(52), card_w, self._y(20),
                        "Digital wallets", self._f(12), GRAY2)

        with self._inet_check_lock:
            online = self._inet_known_online
        if   online is True:  badge_col, badge_txt = (30, 120, 50),  "ONLINE"
        elif online is False: badge_col, badge_txt = (120, 30, 30),  "OFFLINE"
        else:                 badge_col, badge_txt = (80, 80, 80),   "CHECKING..."
        bw_b = _tw(draw, badge_txt, self._f(12)) + self._u(16)
        bh_b = self._y(22)
        bx_b = cx2 + (card_w - bw_b) // 2
        by_b = lbl2_y + self._y(74)
        self._rr(draw, bx_b, by_b, bw_b, bh_b, self._u(6), badge_col)
        self._center_in(draw, bx_b, by_b, bw_b, bh_b, badge_txt, self._f(12), WHITE)

        bx2 = cx2 + bm; bw2 = card_w - bm * 2
        by2 = body_top + card_h - self._y(56); bh2 = self._y(44)
        self._rr(draw, bx2, by2, bw2, bh2, self._u8, BLUE2)
        self._center_in(draw, bx2, by2, bw2, bh2, "SCAN TO PAY", self._f(17), WHITE)

        self._show(img)
        self._set_zones([
            (cx0, body_top, card_w, card_h, self._on_start_coin),
            (cx1, body_top, card_w, card_h, self._on_start_bill),
            (cx2, body_top, card_w, card_h, self._on_qr_selected),
        ])

    def _screen_maintenance(self):
        now  = time.time()
        img, draw = self._new_canvas(MAINT_BG)
        W, H = self.SW, self.SH

        tb_h = self._topbar_h
        draw.rectangle([0, 0, W, tb_h], fill=MAINT_ACC2)
        draw.rectangle([0, 0, self._x(6), tb_h], fill=MAINT_ACC)

        f_title = self._f(26)
        ty = (tb_h - _th(draw, "RAIN SHOE COVER", f_title)) // 2
        draw.text((self._x(24), ty), "RAIN SHOE COVER", font=f_title, fill=WHITE)

        sub = "MAINTENANCE MODE"
        fs  = self._f(15)
        sw  = _tw(draw, sub, fs)
        draw.text((W - self._x(18) - sw,
                   (tb_h - _th(draw, sub, fs)) // 2),
                  sub, font=fs, fill=MAINT_TEXT_HI)

        icon_cx = W // 2
        icon_cy = tb_h + self._y(80)
        icon_r  = self._u(46)

        # Simplified pulse: draw fewer rings to save CPU
        for rr in range(icon_r + self._u(8), icon_r - 1, -2):
            dist  = rr - icon_r
            alpha = max(0, 110 - dist * 14)
            ring_col = (
                min(255, MAINT_ACC[0] * alpha // 110),
                min(255, MAINT_ACC[1] * alpha // 110),
                min(255, MAINT_ACC[2] * alpha // 110),
            )
            draw.ellipse(
                [icon_cx - rr, icon_cy - rr, icon_cx + rr, icon_cy + rr],
                outline=ring_col, width=2,
            )

        draw.ellipse(
            [icon_cx - icon_r, icon_cy - icon_r,
             icon_cx + icon_r, icon_cy + icon_r],
            fill=MAINT_CARD_BG,
            outline=MAINT_ACC,
            width=max(3, self._u(3)),
        )

        wr_w = self._u(12); wr_h = self._u(50)
        wx   = icon_cx - wr_w // 2
        wy   = icon_cy - icon_r + self._u(10)
        draw.rounded_rectangle(
            [wx, wy, wx + wr_w, wy + wr_h],
            radius=self._u(4), fill=MAINT_ACC,
        )
        draw.ellipse(
            [wx - self._u(8), wy - self._u(8),
             wx + wr_w + self._u(8), wy + self._u(18)],
            outline=MAINT_ACC, width=max(3, self._u(3)),
        )
        draw.polygon(
            [(wx - self._u(5),          wy + wr_h),
             (wx + wr_w + self._u(5),   wy + wr_h),
             (wx + wr_w + self._u(12),  wy + wr_h + self._u(14)),
             (wx - self._u(12),         wy + wr_h + self._u(14))],
            fill=MAINT_ACC,
        )

        msg_y = icon_cy + icon_r + self._y(18)
        self._center(draw, "Machine Under Maintenance", self._f(30), WHITE, msg_y)
        self._center(draw, "Arduino controller is not connected.",
                     self._f(17), MAINT_TEXT_HI, msg_y + self._y(44))

        if self._maintenance_reason:
            reason_display = (self._maintenance_reason[:70] + "…") \
                if len(self._maintenance_reason) > 70 \
                else self._maintenance_reason
            self._center(draw, f"Reason: {reason_display}",
                         self._f(13), MAINT_TEXT_LO, msg_y + self._y(76))

        box_w = self._x(560); box_h = self._y(76)
        box_x = (W - box_w) // 2
        box_y = msg_y + self._y(108)
        self._rr(draw, box_x, box_y, box_w, box_h, self._u(10),
                 MAINT_CARD_BG, outline=MAINT_BORDER, outline_w=max(2, self._u(2)))

        inst_lines = [
            "Check USB cable between Raspberry Pi and Arduino",
            "Verify Arduino is powered on  *  Will auto-recover on reconnect",
        ]
        f_inst  = self._f(13)
        inst_lh = _th(draw, "A", f_inst) + self._u(6)
        inst_y  = box_y + (box_h - len(inst_lines) * inst_lh) // 2
        for li, txt in enumerate(inst_lines):
            lw = _tw(draw, txt, f_inst)
            draw.text(((W - lw) // 2, inst_y + li * inst_lh),
                      txt, font=f_inst, fill=MAINT_TEXT_LO)

        n_dots  = 8; dot_r = self._u(5); spacing = self._u(18)
        cx0_d   = W // 2 - (n_dots - 1) * spacing // 2
        dot_y   = box_y + box_h + self._y(18)
        tick    = int(now * 4) % n_dots
        for i in range(n_dots):
            brightness = 255 if i == tick else max(40, 255 - abs(i - tick) * 40)
            col = (
                min(255, MAINT_ACC[0] * brightness // 255),
                min(255, MAINT_ACC[1] * brightness // 255),
                min(255, MAINT_ACC[2] * brightness // 255),
            )
            draw.ellipse(
                [cx0_d + i * spacing - dot_r, dot_y - dot_r,
                 cx0_d + i * spacing + dot_r, dot_y + dot_r],
                fill=col,
            )
        dots_label = "Attempting to reconnect"
        f_dl = self._f(13)
        dl_w = _tw(draw, dots_label, f_dl)
        draw.text(((W - dl_w) // 2, dot_y + dot_r + self._u(6)),
                  dots_label, font=f_dl, fill=MAINT_TEXT_LO)

        fy = self.SH - self._footer_h
        draw.rectangle([0, fy, W, self.SH], fill=(20, 8, 0))
        draw.line([(0, fy), (W, fy)], fill=MAINT_BORDER, width=1)
        f_ft  = self._f(13)
        fh_ft = _th(draw, "A", f_ft)
        fy2   = fy + (self._footer_h - fh_ft) // 2
        left_txt  = "All payments suspended — do not insert coins or bills"
        right_txt = "Auto-recovery enabled"
        draw.text((self._x(18), fy2), left_txt, font=f_ft, fill=MAINT_TEXT_LO)
        draw.text(
            (W - self._x(18) - _tw(draw, right_txt, f_ft), fy2),
            right_txt, font=f_ft, fill=MAINT_TEXT_HI,
        )

        self._show(img)
        self._set_zones([])

    def _screen_maintenance_reinit(self):
        img, draw = self._new_canvas(MAINT_BG)
        W, H = self.SW, self.SH

        tb_h = self._topbar_h
        draw.rectangle([0, 0, W, tb_h], fill=MAINT_ACC2)
        draw.rectangle([0, 0, self._x(6), tb_h], fill=MAINT_ACC)
        f_title = self._f(26)
        ty = (tb_h - _th(draw, "RAIN SHOE COVER", f_title)) // 2
        draw.text((self._x(24), ty), "RAIN SHOE COVER", font=f_title, fill=WHITE)
        sub = "RECONNECTING..."
        fs  = self._f(15)
        sw  = _tw(draw, sub, fs)
        draw.text((W - self._x(18) - sw,
                   (tb_h - _th(draw, sub, fs)) // 2),
                  sub, font=fs, fill=MAINT_TEXT_HI)

        self._center(draw, "Arduino Reconnected!", self._f(32), MAINT_ACC, tb_h + self._y(40))
        self._center(draw, "Running system reinitialisation...",
                     self._f(18), MAINT_TEXT_HI, tb_h + self._y(88))

        steps   = ["Iris Mechanism", "Stepper Motors", "Coin/Bill Reader"]
        start_y = tb_h + self._y(138)
        for i, (name, done) in enumerate(zip(steps, self._init_acks)):
            if done:                       symbol, col = "OK", GREEN
            elif i == self._init_step:     symbol, col = "...", MAINT_ACC
            else:                          symbol, col = "--", GRAY
            self._center(draw, f"{symbol}  {name}", self._f(18), col,
                         start_y + i * self._y(40))

        fy = self.SH - self._footer_h
        draw.rectangle([0, fy, W, self.SH], fill=(20, 8, 0))
        draw.line([(0, fy), (W, fy)], fill=MAINT_BORDER, width=1)
        f_ft = self._f(13)
        fh_ft = _th(draw, "A", f_ft)
        fy2   = fy + (self._footer_h - fh_ft) // 2
        txt = "Reinitialising — please wait"
        draw.text(((W - _tw(draw, txt, f_ft)) // 2, fy2),
                  txt, font=f_ft, fill=MAINT_TEXT_LO)

        self._show(img)
        self._set_zones([])

    def _screen_stock_empty(self, waiting_for_refill=False):
        img, draw = self._new_canvas((30, 5, 5))
        W  = self.SW
        tb_h  = self._topbar(img, draw, subtitle="STORAGE EMPTY")
        icon_y = tb_h + self._y(30)
        icon_r = self._u(50)
        ix = W // 2
        draw.ellipse([ix - icon_r, icon_y, ix + icon_r, icon_y + icon_r * 2], fill=RED)
        self._center_in(draw, ix - icon_r, icon_y,
                        icon_r * 2, icon_r * 2, "!", self._f(56), WHITE)
        msg_y = icon_y + icon_r * 2 + self._y(20)
        self._center(draw, "Storage is Empty", self._f(32), WHITE, msg_y)
        self._center(draw, "Please refill the shoe covers before continuing.",
                     self._f(16), (220, 160, 160), msg_y + self._y(46))
        dots = "." * (int(time.time() * 1.5) % 4)
        self._center(draw, f"Waiting for refill{dots}",
                     self._f(14), ORANGE, msg_y + self._y(90))
        if waiting_for_refill:
            self._footer(draw, left="Left cover dispensed — awaiting refill for right")
        else:
            self._footer(draw, left="Machine out of service", right="Awaiting refill")
        self._show(img)
        self._set_zones([])

    def _screen_jammed(self):
        img, draw = self._new_canvas((28, 6, 6))
        W, H = self.SW, self.SH
        tb_h = self._topbar_h
        draw.rectangle([0, 0, self.SW, tb_h], fill=(160, 20, 20))
        draw.text((self._x(18), (tb_h - _th(draw, "A", self._f(28))) // 2),
                  "RAIN SHOE COVER", font=self._f(28), fill=WHITE)
        subtitle = "SHOE COVER JAMMED"
        fs = self._f(15)
        sw = _tw(draw, subtitle, fs)
        draw.text((self.SW - self._x(18) - sw,
                   (tb_h - _th(draw, subtitle, fs)) // 2),
                  subtitle, font=fs, fill=YELLOW)
        icon_cy = tb_h + self._y(70)
        tri_r   = self._u(52)
        tri_pts = [(W//2, icon_cy - tri_r),
                   (W//2 - tri_r, icon_cy + tri_r),
                   (W//2 + tri_r, icon_cy + tri_r)]
        draw.polygon(tri_pts, fill=YELLOW)
        draw.polygon(tri_pts, outline=(200, 160, 0), width=max(2, self._u(2)))
        self._center_in(draw, W//2 - tri_r, icon_cy - tri_r,
                        tri_r * 2, tri_r * 2, "!", self._f(42), DARK)
        msg_y = icon_cy + tri_r + self._y(22)
        self._center(draw, "Shoe Cover Jammed", self._f(34), WHITE, msg_y)
        self._center(draw, "The cover did not reach the dispensing slot.",
                     self._f(16), (230, 180, 180), msg_y + self._y(50))
        self._center(draw, "Maintenance required — please clear the jam.",
                     self._f(15), GRAY2, msg_y + self._y(84))
        dots = "." * (int(time.time() * 1.5) % 4)
        self._center(draw, f"Waiting for sensor to clear{dots}",
                     self._f(14), ORANGE, msg_y + self._y(122))
        self._footer(draw, left="Machine halted — do not insert coins",
                     right="Contact operator")
        self._show(img)
        self._set_zones([])

    def _screen_jammed_reinit(self):
        img, draw = self._new_canvas((10, 20, 10))
        self._center(draw, "RAIN SHOE COVER", self._f(40), GREEN, self._y(50))
        self._center(draw, "Jam cleared — reinitializing...",
                     self._f(20), (120, 200, 120), self._y(108))
        steps   = ["Iris Mechanism", "Stepper Motors", "Coin/Bill Reader"]
        start_y = self._y(165)
        for i, (name, done) in enumerate(zip(steps, self._reinit_acks)):
            if done:                       symbol, col = "OK", GREEN
            elif i == self._reinit_step:   symbol, col = "...", ORANGE
            else:                          symbol, col = "--", GRAY
            self._center(draw, f"{symbol}  {name}", self._f(18), col,
                         start_y + i * self._y(40))
        self._show(img)
        self._set_zones([])

    def _screen_coin_loading(self):
        elapsed   = time.time() - self._coin_load_start
        frac      = min(1.0, elapsed / COIN_LOAD_SECS)
        remaining = max(0, COIN_LOAD_SECS - int(elapsed))
        img, draw = self._new_canvas(WHITE)
        W  = self.SW
        tb_h = self._topbar(img, draw, subtitle="COIN SLOT PAYMENT", bar_color=ORANGE)
        cw = self._x(500); ch = self._y(190)
        cx = (W - cw) // 2; cy = tb_h + self._y(40); r = self._u12
        self._rr(draw, cx, cy, cw, ch, r, WHITE, outline=ORANGE,
                 outline_w=max(3, self._u(3)))
        self._center_in(draw, cx, cy, cw, self._y(54), "Please Wait", self._f(28), DARK)
        self._center_in(draw, cx, cy + self._y(54), cw, self._y(38),
                        f"Activating coin slot in {remaining}s...", self._f(18), ORANGE)
        bp = self._u(24)
        bx = cx + bp; bw = cw - bp * 2; by = cy + self._y(104); bh = self._y(30)
        self._progress_bar(draw, bx, by, bw, bh, frac, bg=(220, 220, 220),
                           fg=GREEN if frac >= 1.0 else ORANGE)
        self._center_in(draw, bx, by, bw, bh, f"{int(frac * 100)}%", self._f(15), DARK)
        self._center_in(draw, cx, cy + self._y(146), cw, self._y(30),
                        "Insert coins once the slot is active", self._f(13), GRAY)
        self._footer(draw, left="Activating coin slot...")
        self._show(img)
        self._set_zones([])

    def _screen_coin(self):
        with self._coin_lock:
            inserted = self._coin_credit
            inserts  = list(self._coin_inserts)
        frac   = min(1.0, inserted / PAYMENT_TARGET_COIN)
        pesos  = inserted / 100.0
        target = PAYMENT_TARGET_COIN / 100.0
        now    = time.time()

        if (not self._timeout_warning_shown
                and max(0, COIN_SESSION_SECS - (now - self._coin_session_start)) <= 60):
            self._show_timeout_warning   = True
            self._timeout_warning_shown  = True
            self._timeout_popup_rendered = False

        if self._show_timeout_warning and self._timeout_popup_rendered:
            return
        if self._show_exact_warning and self._exact_popup_rendered:
            return

        img, draw = self._new_canvas(WHITE)
        W, H = self.SW, self.SH
        tb_h = self._topbar(img, draw,
                            subtitle=f"Target: P{target:.2f}  *  Exact only",
                            bar_color=ORANGE)

        aw = self._x(380); ah = self._y(90)
        ax = (W - aw) // 2; ay = tb_h + self._y(12); ar = self._u12
        out_col = GREEN if inserted >= PAYMENT_TARGET_COIN else ORANGE
        self._rr(draw, ax, ay, aw, ah, ar, WHITE, outline=out_col,
                 outline_w=max(3, self._u(3)))
        self._center_in(draw, ax, ay, aw, ah, f"₱{pesos:.2f}", self._f(52),
                        GREEN if inserted >= PAYMENT_TARGET_COIN else DARK)

        bx = self._x(60); bw = W - self._x(120)
        by = ay + ah + self._y(10); bh = self._y(36)
        bar_fg = ORANGE if frac < 0.5 else (GOLD if frac < 1.0 else GREEN)
        self._progress_bar(draw, bx, by, bw, bh, frac, bg=(220, 220, 220), fg=bar_fg)
        self._center_in(draw, bx, by, bw, bh, f"{int(frac * 100)}%", self._f(20), DARK)

        if inserted >= PAYMENT_TARGET_COIN:
            status, sc = "Amount reached!  Dispensing...", GREEN
        else:
            needed = (PAYMENT_TARGET_COIN - inserted) / 100.0
            status, sc = f"₱{needed:.2f} more needed", DARK
        sy = by + bh + self._y(10)
        self._center(draw, status, self._f(18), sc, sy)
        self._center(draw, "Exact amount only  *  No change is given  *  Excess is non-refundable",
                     self._f(12), RED, sy + self._y(32))

        elapsed   = now - self._coin_session_start
        remaining = max(0, int(COIN_SESSION_SECS - elapsed))
        mm, ss    = remaining // 60, remaining % 60
        t_col = RED if remaining <= 30 else (ORANGE if remaining <= 60 else GRAY)
        self._center(draw, f"Session expires in  {mm:02d}:{ss:02d}",
                     self._f(15), t_col, sy + self._y(60))

        if inserts:
            img_row_y  = sy + self._y(92)
            img_size   = self._u(30)
            img_gap    = self._u(8)
            max_show   = min(len(inserts), 10)
            row_w      = max_show * img_size + (max_show - 1) * img_gap
            row_x      = (W - row_w) // 2
            for idx in range(max_show):
                denom = inserts[idx]
                ix = row_x + idx * (img_size + img_gap)
                path = COIN_ASSET_PATHS.get(denom)
                ok = False
                if path:
                    ok = _paste_asset(img, path, ix, img_row_y, img_size, img_size)
                if not ok:
                    draw.ellipse([ix, img_row_y, ix + img_size, img_row_y + img_size],
                                 fill=GOLD)
                    lbl = {100:"1", 500:"5", 1000:"10", 2000:"20"}.get(denom, "?")
                    self._center_in(draw, ix, img_row_y, img_size, img_size,
                                    lbl, self._f(10), DARK)
        else:
            self._center(draw, "Accepted: ₱1  ₱5  ₱10  ₱20 coins",
                         self._f(15), GRAY, sy + self._y(94))

        self._footer(draw, left="Insert coin", right="₱20.00 per pair  *  No change")

        zones = []
        if self._show_timeout_warning and not self._timeout_popup_rendered:
            self._draw_timeout_warning_popup(img, draw, payment_type="coin")
            self._timeout_popup_rendered = True
            pop_w = self._x(500); pop_h = self._y(240)
            pop_x = (self.SW - pop_w) // 2; pop_y = (self.SH - pop_h) // 2
            ok_w = self._x(220); ok_h = self._y(46)
            ok_x = pop_x + (pop_w - ok_w) // 2
            ok_y = pop_y + pop_h - self._y(62)
            zones.insert(0, (ok_x, ok_y, ok_w, ok_h, self._on_dismiss_timeout_warning))
        elif self._show_exact_warning and not self._exact_popup_rendered:
            self._draw_exact_warning_popup(img, draw)
            self._exact_popup_rendered = True
            pop_w = self._x(500); pop_h = self._y(220)
            pop_x = (self.SW - pop_w) // 2; pop_y = (self.SH - pop_h) // 2
            ok_w = self._x(200); ok_h = self._y(46)
            ok_x = pop_x + (pop_w - ok_w) // 2
            ok_y = pop_y + pop_h - self._y(62)
            zones.insert(0, (ok_x, ok_y, ok_w, ok_h, self._on_dismiss_warning))

        self._show(img)
        self._set_zones(zones)

    def _screen_bill_loading(self):
        elapsed   = time.time() - self._bill_load_start
        frac      = min(1.0, elapsed / BILL_LOAD_SECS)
        remaining = max(0, BILL_LOAD_SECS - int(elapsed))
        img, draw = self._new_canvas(WHITE)
        W  = self.SW
        tb_h = self._topbar(img, draw, subtitle="BILL ACCEPTOR PAYMENT", bar_color=GREEN)
        cw = self._x(500); ch = self._y(190)
        cx = (W - cw) // 2; cy = tb_h + self._y(40); r = self._u12
        self._rr(draw, cx, cy, cw, ch, r, WHITE, outline=GREEN2,
                 outline_w=max(3, self._u(3)))
        self._center_in(draw, cx, cy, cw, self._y(54), "Please Wait", self._f(28), DARK)
        self._center_in(draw, cx, cy + self._y(54), cw, self._y(38),
                        f"Activating bill acceptor in {remaining}s...", self._f(18), GREEN2)
        bp = self._u(24)
        bx = cx + bp; bw = cw - bp * 2; by = cy + self._y(104); bh = self._y(30)
        self._progress_bar(draw, bx, by, bw, bh, frac, bg=(220, 220, 220),
                           fg=GREEN if frac >= 1.0 else GREEN2)
        self._center_in(draw, bx, by, bw, bh, f"{int(frac * 100)}%", self._f(15), DARK)
        self._center_in(draw, cx, cy + self._y(146), cw, self._y(30),
                        "Insert ₱20 bill once the acceptor is active", self._f(13), GRAY)
        self._footer(draw, left="Activating bill acceptor...")
        self._show(img)
        self._set_zones([])

    def _screen_bill(self):
        with self._bill_lock:
            inserted = self._bill_credit
        frac   = min(1.0, inserted / PAYMENT_TARGET_BILL)
        pesos  = inserted / 100.0
        target = PAYMENT_TARGET_BILL / 100.0
        now    = time.time()

        if (not self._timeout_warning_shown
                and max(0, BILL_SESSION_SECS - (now - self._bill_session_start)) <= 30):
            self._show_timeout_warning   = True
            self._timeout_warning_shown  = True
            self._timeout_popup_rendered = False

        if self._show_timeout_warning and self._timeout_popup_rendered:
            return

        img, draw = self._new_canvas(WHITE)
        W, H = self.SW, self.SH
        tb_h = self._topbar(img, draw,
                            subtitle=f"Target: P{target:.2f}",
                            bar_color=GREEN)

        aw = self._x(380); ah = self._y(90)
        ax = (W - aw) // 2; ay = tb_h + self._y(12); ar = self._u12
        out_col = GREEN if inserted >= PAYMENT_TARGET_BILL else GREEN2
        self._rr(draw, ax, ay, aw, ah, ar, WHITE, outline=out_col,
                 outline_w=max(3, self._u(3)))
        self._center_in(draw, ax, ay, aw, ah, f"₱{pesos:.2f}", self._f(52),
                        GREEN if inserted >= PAYMENT_TARGET_BILL else DARK)

        bx = self._x(60); bw = W - self._x(120)
        by = ay + ah + self._y(10); bh = self._y(36)
        bar_fg = GREEN2 if frac < 1.0 else GREEN
        self._progress_bar(draw, bx, by, bw, bh, frac, bg=(220, 220, 220), fg=bar_fg)
        self._center_in(draw, bx, by, bw, bh, f"{int(frac * 100)}%", self._f(20), DARK)

        if inserted >= PAYMENT_TARGET_BILL:
            status, sc = "₱20 Bill accepted!  Dispensing...", GREEN
        else:
            status, sc = "Waiting for ₱20 bill...", DARK
        sy = by + bh + self._y(10)
        self._center(draw, status, self._f(18), sc, sy)
        self._center(draw, "Only ₱20 bills are accepted  *  No change given",
                     self._f(12), RED, sy + self._y(32))

        elapsed   = now - self._bill_session_start
        remaining = max(0, int(BILL_SESSION_SECS - elapsed))
        mm, ss    = remaining // 60, remaining % 60
        t_col = RED if remaining <= 15 else (ORANGE if remaining <= 30 else GRAY)
        self._center(draw, f"Session expires in  {mm:02d}:{ss:02d}",
                     self._f(15), t_col, sy + self._y(60))

        bill_w = self._x(180); bill_h = self._y(90)
        bill_x = (W - bill_w) // 2
        bill_y = sy + self._y(84)
        ok = _paste_asset(img, BILL_20_ASSET_PATH, bill_x, bill_y, bill_w, bill_h)
        if not ok:
            self._center(draw, "Insert a single ₱20 bill into the acceptor",
                         self._f(15), GRAY, sy + self._y(94))

        self._footer(draw, left="Insert ₱20 bill", right="₱20.00 only  *  No change")

        zones = []
        if self._show_timeout_warning and not self._timeout_popup_rendered:
            self._draw_timeout_warning_popup(img, draw, payment_type="bill")
            self._timeout_popup_rendered = True
            pop_w = self._x(500); pop_h = self._y(240)
            pop_x = (self.SW - pop_w) // 2; pop_y = (self.SH - pop_h) // 2
            ok_w = self._x(220); ok_h = self._y(46)
            ok_x = pop_x + (pop_w - ok_w) // 2
            ok_y = pop_y + pop_h - self._y(62)
            zones.insert(0, (ok_x, ok_y, ok_w, ok_h, self._on_dismiss_timeout_warning))

        self._show(img)
        self._set_zones(zones)

    def _draw_exact_warning_popup(self, img: Image.Image, draw: ImageDraw.Draw):
        W, H = self.SW, self.SH
        base   = img.convert("RGBA")
        dimmer = Image.new("RGBA", (W, H), (0, 0, 0, 160))
        base.alpha_composite(dimmer)
        img.paste(base.convert("RGB"), (0, 0))
        draw = ImageDraw.Draw(img)

        pop_w  = self._x(500); pop_h = self._y(220)
        pop_x  = (W - pop_w) // 2; pop_y = (H - pop_h) // 2
        pop_r  = self._u14
        self._rr(draw, pop_x, pop_y, pop_w, pop_h, pop_r, (60, 15, 15),
                 outline=(220, 60, 60), outline_w=max(2, self._u(2)))

        self._center(draw, "! Exact Amount Only", self._f(24), YELLOW,
                     pop_y + self._y(16))

        hl  = "Exact Amount Only"
        f_hl = self._f(22)
        hl_w = _tw(draw, hl, f_hl)
        draw.text(((W - hl_w) // 2, pop_y + self._y(58)),
                  hl, font=f_hl, fill=WHITE)

        lines = [
            "You are close to ₱20.00.",
            "Amounts over ₱20.00 are NON-REFUNDABLE",
            "and will NOT be credited back.",
        ]
        f_body = self._f(14)
        line_h = _th(draw, "A", f_body) + self._u(4)
        body_y = pop_y + self._y(90)
        for line in lines:
            lw = _tw(draw, line, f_body)
            col = (255, 160, 60) if "NON-REFUNDABLE" in line else (230, 200, 200)
            draw.text(((W - lw) // 2, body_y), line, font=f_body, fill=col)
            body_y += line_h

        ok_w = self._x(200); ok_h = self._y(46)
        ok_x = pop_x + (pop_w - ok_w) // 2
        ok_y = pop_y + pop_h - self._y(62)
        self._rr(draw, ok_x, ok_y, ok_w, ok_h, self._u8, (180, 40, 40))
        draw.rounded_rectangle([ok_x, ok_y, ok_x + ok_w, ok_y + ok_h],
                                radius=self._u8, outline=(255, 100, 100),
                                width=max(1, self._u(1)))
        self._center_in(draw, ok_x, ok_y, ok_w, ok_h,
                        "I Understand", self._f(18), WHITE)

    def _draw_timeout_warning_popup(self, img: Image.Image, draw: ImageDraw.Draw,
                                    payment_type: str = "coin"):
        W, H = self.SW, self.SH
        base = img.convert("RGBA")
        dimmer = Image.new("RGBA", (W, H), (0, 0, 0, 160))
        base.alpha_composite(dimmer)
        img.paste(base.convert("RGB"), (0, 0))
        draw = ImageDraw.Draw(img)

        pop_w = self._x(500); pop_h = self._y(240)
        pop_x = (W - pop_w) // 2; pop_y = (H - pop_h) // 2
        pop_r = self._u14
        self._rr(draw, pop_x, pop_y, pop_w, pop_h, pop_r, (15, 30, 55),
                 outline=BLUE2, outline_w=max(2, self._u(2)))

        self._center(draw, "Session Ending Soon", self._f(22), WHITE, pop_y + self._y(14))

        if payment_type == "coin":
            lines = [
                "You have about 1 minute left to insert coins.",
                "Any coins already inserted will be forfeited by the machine",
                "and cannot be returned once the session ends.",
            ]
        elif payment_type == "bill":
            lines = [
                "You have about 1 minute left to insert a bill.",
                "Please insert your ₱20 bill before the session closes.",
                "Unused sessions end automatically — no amount is held.",
            ]
        else:
            lines = [
                "Only 30 seconds left to complete your QR payment!",
                "Scan the QR code now and confirm the ₱20.00 payment",
                "before the code expires — it cannot be reused.",
            ]

        f_body = self._f(14)
        line_h = _th(draw, "A", f_body) + self._u(4)
        body_y = pop_y + self._y(58)
        for line in lines:
            lw = _tw(draw, line, f_body)
            col = (255, 180, 80) if "cannot be returned" in line else (210, 210, 230)
            draw.text(((W - lw) // 2, body_y), line, font=f_body, fill=col)
            body_y += line_h

        ok_w = self._x(220); ok_h = self._y(46)
        ok_x = pop_x + (pop_w - ok_w) // 2
        ok_y = pop_y + pop_h - self._y(62)
        self._rr(draw, ok_x, ok_y, ok_w, ok_h, self._u8, BLUE2)
        draw.rounded_rectangle([ok_x, ok_y, ok_x + ok_w, ok_y + ok_h],
                               radius=self._u8, outline=(100, 180, 255),
                               width=max(1, self._u(1)))
        self._center_in(draw, ok_x, ok_y, ok_w, ok_h,
                        "Got it, I'll hurry!", self._f(17), WHITE)

    def _screen_success(self):
        img, draw = self._new_canvas((5, 50, 5))
        method = self._dispense_method
        self._center(draw, "Payment",   self._f(90), GREEN, self._y(130))
        self._center(draw, "Received!", self._f(90), GREEN, self._y(240))
        if method:
            self._center(draw, f"via {method}", self._f(22), GRAY2, self._y(355))
        self._show(img)
        self._set_zones([])

    def _screen_dispensing(self, stage: int):
        now   = time.time()
        blink = int(now * 2) % 2
        stage_info = {
            1: ("LEFT FOOT",           "Dispensing left cover...",       BLUE),
            2: ("LEFT FOOT",           "Place your LEFT foot now!",      ORANGE),
            3: ("LEFT -> RIGHT",       "Left done — preparing right...", GRAY),
            4: ("RIGHT FOOT",          "Dispensing right cover...",      BLUE),
            5: ("RIGHT FOOT",          "Place your RIGHT foot now!",     ORANGE),
            6: ("BOTH COVERS APPLIED", "Both covers on!",                GREEN),
            7: ("DONE",                "Enjoy! Have a dry day :)",       GREEN),
            8: ("DONE",                "Thank you for your purchase!",   GREEN),
        }
        title, subtitle, col = stage_info.get(
            stage, ("Processing...", "Please wait...", GRAY))
        if stage in (1, 4) and blink:
            subtitle = subtitle.rstrip(".") + "   "
        img, draw = self._new_canvas((5, 15, 5))
        W, H  = self.SW, self.SH
        tb_h  = self._topbar(img, draw, subtitle="DISPENSING YOUR PAIR")
        method = self._dispense_method
        if method:
            self._center(draw, f"Paid via {method}", self._f(13),
                         (100, 180, 100), tb_h + self._y(12))
        title_y = tb_h + self._y(48)
        self._center(draw, title, self._f(30), col, title_y)
        self._center(draw, subtitle, self._f(20), WHITE, title_y + self._y(46))
        steps = [("L-Dispense",1),("L-Place",2),("L-Worn",3),
                 ("R-Dispense",4),("R-Place",5),("R-Worn",6),("Done",7)]
        dot_r   = self._u(13)
        gap     = self._u(62)
        total_w = len(steps) * dot_r * 2 + (len(steps) - 1) * (gap - dot_r * 2)
        prog_y  = H - self._y(90)
        prog_x  = (W - total_w) // 2 + dot_r
        f_lbl   = self._f(11)
        for i, (label, snum) in enumerate(steps):
            dx = prog_x + i * gap
            if stage > snum:    fill = GREEN
            elif stage == snum: fill = col if not blink else (50, 100, 50)
            else:               fill = (40, 60, 40)
            draw.ellipse([dx - dot_r, prog_y - dot_r,
                          dx + dot_r, prog_y + dot_r], fill=fill)
            lw = _tw(draw, label, f_lbl)
            draw.text((dx - lw // 2, prog_y + dot_r + self._u(4)),
                      label, font=f_lbl, fill=(120, 165, 120))
        self._footer(draw, left=f"Stage {stage}",
                     right="Do not remove foot during process")
        self._show(img)
        self._set_zones([])

    def _screen_generating(self):
        now = time.time()
        img, draw = self._new_canvas(WHITE)
        W  = self.SW
        tb_h = self._topbar(img, draw, subtitle="SCAN TO PAY")

        logo_h   = self._y(54); logo_w = self._x(80); logo_gap = self._x(20)
        total_lw = logo_w * 2 + logo_gap
        logo_x0  = (W - total_lw) // 2
        logo_y0  = tb_h + self._y(18)
        gc_ok = _paste_asset(img, GCASH_LOGO_PATH,
                             logo_x0, logo_y0, logo_w, logo_h)
        if not gc_ok:
            self._rr(draw, logo_x0, logo_y0, logo_w, logo_h, self._u(6), BLUE2)
            self._center_in(draw, logo_x0, logo_y0, logo_w, logo_h, "GCash", self._f(14), WHITE)
        maya_ok = _paste_asset(img, MAYA_LOGO_PATH,
                               logo_x0 + logo_w + logo_gap, logo_y0, logo_w, logo_h)
        if not maya_ok:
            self._rr(draw, logo_x0 + logo_w + logo_gap, logo_y0, logo_w, logo_h,
                     self._u(6), (0, 160, 80))
            self._center_in(draw, logo_x0 + logo_w + logo_gap, logo_y0, logo_w, logo_h,
                            "Maya", self._f(14), WHITE)

        cw = self._x(400); ch = self._y(160)
        cx = (W - cw) // 2
        cy = logo_y0 + logo_h + self._y(10)
        cr = self._u(16)
        self._rr(draw, cx, cy, cw, ch, cr, WHITE, outline=BLUE2,
                 outline_w=max(3, self._u(3)))
        self._center_in(draw, cx, cy, cw, self._y(64), "Creating", self._f(28), DARK)
        self._center_in(draw, cx, cy + self._y(64), cw, self._y(48),
                        "QR Code...", self._f(22), BLUE2)
        n_dots = 8; dot_r = self._u(5); spacing = self._u(18)
        cx0   = W // 2 - (n_dots - 1) * spacing // 2
        spin_y = cy + self._y(122)
        tick  = int(now * 6) % n_dots
        for i in range(n_dots):
            brightness = 255 if i == tick else max(40, 255 - abs(i - tick) * 40)
            col = (0, brightness // 3, brightness)
            draw.ellipse([cx0 + i * spacing - dot_r, spin_y - dot_r,
                          cx0 + i * spacing + dot_r, spin_y + dot_r], fill=col)
        self._footer(draw, left="Please wait — generating QR code")
        self._show(img)
        self._set_zones([])

    def _screen_qr(self, qr: Image.Image):
        now = time.time()
        elapsed   = now - self._qr_start_time
        remaining = max(0, QR_PAYMENT_TIMEOUT - elapsed)
        mins, secs = int(remaining // 60), int(remaining % 60)

        img, draw = self._new_canvas(WHITE)
        W, H = self.SW, self.SH
        tb_h = self._topbar(img, draw, subtitle="SCAN TO PAY")
        foot_y = H - self._footer_h
        body_h  = foot_y - tb_h

        qr_pan_w = self._x(310); qr_pan_h = body_h - self._y(20)
        qr_pan_x = self._x(20);  qr_pan_y = tb_h + self._y(10)
        qr_pan_r = self._u12
        self._rr(draw, qr_pan_x, qr_pan_y, qr_pan_w, qr_pan_h, qr_pan_r, WHITE,
                 outline=BLUE2, outline_w=max(3, self._u(3)))

        border  = max(4, self._u8)
        qr_size = min(qr_pan_w - border * 4, qr_pan_h - self._y(60))
        qr_key  = (id(qr), qr_size)
        if self._qr_resized_src != qr_key:
            qr_res    = qr.convert("RGB").resize((qr_size, qr_size), Image.LANCZOS)
            bordered  = Image.new("RGB", (qr_size + border * 2, qr_size + border * 2), WHITE)
            bordered.paste(qr_res, (border, border))
            self._qr_resized     = bordered
            self._qr_resized_src = qr_key

        qr_x = qr_pan_x + (qr_pan_w - self._qr_resized.width) // 2
        qr_y = qr_pan_y + self._y(8)
        img.paste(self._qr_resized, (qr_x, qr_y))

        timer_col = RED if remaining < 60 else BLUE2
        timer_txt = f"Expires in  {mins:02d}:{secs:02d}"
        self._center_in(draw, qr_pan_x, qr_y + self._qr_resized.height,
                        qr_pan_w,
                        qr_pan_y + qr_pan_h - qr_y - self._qr_resized.height,
                        timer_txt, self._f(15), timer_col)

        rx = qr_pan_x + qr_pan_w + self._x(14)
        rw = W - rx - self._x(20)

        pr_h = self._y(70)
        self._rr(draw, rx, qr_pan_y, rw, pr_h, self._u(10), WHITE,
                 outline=BLUE2, outline_w=max(3, self._u(3)))
        self._center_in(draw, rx, qr_pan_y, rw, self._y(36),
                        f"₱{2000 / 100:.2f}", self._f(28), DARK)
        self._center_in(draw, rx, qr_pan_y + self._y(36), rw, self._y(34),
                        "GCash   Maya   *   Exact amount", self._f(13), GRAY)

        logo_panel_y = qr_pan_y + pr_h + self._y(8)
        logo_panel_h = self._y(58)
        logo_panel_w = rw
        self._rr(draw, rx, logo_panel_y, logo_panel_w, logo_panel_h, self._u8,
                 (240, 248, 255), outline=BLUE2, outline_w=max(1, self._u(1)))
        logo_h2  = self._y(42); logo_w2 = rw // 2 - self._x(12)
        logo_y2  = logo_panel_y + (logo_panel_h - logo_h2) // 2
        logo_x_gc   = rx + self._x(6)
        logo_x_maya = rx + rw // 2 + self._x(6)
        gc2_ok = _paste_asset(img, GCASH_LOGO_PATH,
                              logo_x_gc, logo_y2, logo_w2, logo_h2)
        if not gc2_ok:
            self._rr(draw, logo_x_gc, logo_y2, logo_w2, logo_h2, self._u(4), BLUE2)
            self._center_in(draw, logo_x_gc, logo_y2, logo_w2, logo_h2,
                            "GCash", self._f(13), WHITE)
        maya2_ok = _paste_asset(img, MAYA_LOGO_PATH,
                                logo_x_maya, logo_y2, logo_w2, logo_h2)
        if not maya2_ok:
            self._rr(draw, logo_x_maya, logo_y2, logo_w2, logo_h2, self._u(4), (0, 160, 80))
            self._center_in(draw, logo_x_maya, logo_y2, logo_w2, logo_h2,
                            "Maya", self._f(13), WHITE)

        inst_y = logo_panel_y + logo_panel_h + self._y(10)
        lines  = [
            "1. Open GCash or Maya",
            "2. Tap 'Scan QR'",
            "3. Point at the QR code",
            "4. Confirm ₱20.00 payment",
            "5. Dispense begins automatically",
        ]
        f_inst = self._f(13)
        inst_lh = _th(draw, "A", f_inst) + self._u(6)
        for li, txt in enumerate(lines):
            lw = _tw(draw, txt, f_inst)
            draw.text((rx + (rw - lw) // 2, inst_y + li * inst_lh),
                      txt, font=f_inst, fill=GRAY)

        note_y = inst_y + len(lines) * inst_lh + self._y(8)
        note_lines = ["Exact ₱20.00 charged.", "NO CHANGE, NO REFUND."]
        f_note = self._f(12)
        note_lh = _th(draw, "A", f_note) + self._u(4)
        for li, txt in enumerate(note_lines):
            lw = _tw(draw, txt, f_note)
            draw.text((rx + (rw - lw) // 2, note_y + li * note_lh),
                      txt, font=f_note, fill=(220, 150, 60))

        self._footer(draw, left="GCash / Maya QR payment",
                     right=f"Expires in {mins:02d}:{secs:02d}")

        if (not self._qr_timeout_warning_shown
                and remaining <= 30):
            self._show_qr_timeout_warning = True
            self._qr_timeout_warning_shown = True
            self._qr_timeout_popup_rendered = False

        if self._show_qr_timeout_warning and self._qr_timeout_popup_rendered:
            return

        zones = []
        if self._show_qr_timeout_warning and not self._qr_timeout_popup_rendered:
            self._draw_timeout_warning_popup(img, draw, payment_type="qr")
            self._qr_timeout_popup_rendered = True
            pop_w = self._x(500);
            pop_h = self._y(240)
            pop_x = (self.SW - pop_w) // 2;
            pop_y = (self.SH - pop_h) // 2
            ok_w = self._x(220);
            ok_h = self._y(46)
            ok_x = pop_x + (pop_w - ok_w) // 2
            ok_y = pop_y + pop_h - self._y(62)
            zones.insert(0, (ok_x, ok_y, ok_w, ok_h,
                             self._on_dismiss_qr_timeout_warning))

        self._show(img)
        self._set_zones(zones)

    def _screen_no_internet(self):
        now     = time.time()
        elapsed = now - self._no_internet_start
        remaining = max(0, int(NO_INTERNET_TIMEOUT - elapsed))
        img, draw = self._new_canvas((20, 5, 5))
        W  = self.SW
        tb_h = self._topbar(img, draw, subtitle="NO INTERNET", bar_color=(140, 20, 20))
        self._center(draw, "No Internet Connection", self._f(32), WHITE, tb_h + self._y(40))
        self._center(draw, "QR code payment is unavailable.", self._f(18),
                     (220, 160, 160), tb_h + self._y(92))
        self._center(draw, "You can still pay using Coin Slot or Bill Acceptor.",
                     self._f(16), GRAY2, tb_h + self._y(130))
        self._center(draw, f"Returning to home in {remaining}s...",
                     self._f(14), ORANGE, tb_h + self._y(168))
        self._footer(draw, left="QR unavailable — use Coin Slot or Bill Acceptor")
        self._show(img)
        self._set_zones([])

    # ── Main machine loop ─────────────────────────────────────────────────────

    def _machine_loop(self):
        self.state = State.INIT
        self._mark_dirty()
        threading.Thread(target=self._run_init, daemon=True, name="init").start()

        _prev_state = State.INIT

        while self.running:
            s   = self.state
            now = time.time()

            if s == State.INIT:
                if self._dirty:
                    self._screen_init()

            elif s == State.HOME:
                if self._dirty:
                    self._screen_home()
                if self._stock_poll_due(HOME_STOCK_POLL_SECS):
                    self._poll_stock()
                if not self._stock_check_pending and self._stock_status is False:
                    self.state = State.STOCK_EMPTY
                    self._mark_dirty()

            elif s == State.MAINTENANCE:
                if self._reinit_running:
                    self._screen_maintenance_reinit()
                else:
                    self._screen_maintenance()

            elif s == State.STOCK_EMPTY:
                mid_dispense = (self._dispense_stage == 3)
                if _prev_state != State.STOCK_EMPTY:
                    self._mailer.notify_stock_empty(mid_dispense=mid_dispense)
                if self._dirty:
                    self._screen_stock_empty(waiting_for_refill=mid_dispense)
                if self._stock_poll_due(HOME_STOCK_POLL_SECS):
                    self._poll_stock()
                if not self._stock_check_pending and self._stock_status is True:
                    if mid_dispense:
                        self._dispense_stage = 4
                        self._stage_start    = now
                        self._send("DISPENSE_RIGHT")
                        self.state = State.DISPENSING
                    else:
                        self.state = State.HOME
                    self._mark_dirty()

            elif s == State.JAMMED:
                if _prev_state != State.JAMMED:
                    self._mailer.notify_jammed(dispense_stage=self._dispense_stage)
                if self._reinit_in_progress:
                    self._screen_jammed_reinit()
                else:
                    self._screen_jammed()
                    if self._jam_cleared:
                        self._jam_cleared  = False
                        self._jam_detected = False
                        threading.Thread(
                            target=self._run_reinit_after_jam,
                            daemon=True, name="reinit",
                        ).start()

            elif s == State.COIN_LOADING:
                self._screen_coin_loading()
                if now - self._coin_load_start >= COIN_LOAD_SECS:
                    self._coin_active        = True
                    self._coin_payment_ready = False
                    self._coin_session_start = now
                    self.state = State.COIN
                    self._mark_dirty()

            elif s == State.COIN:
                self._screen_coin()
                if self._coin_payment_ready:
                    self._coin_payment_ready = False
                    self._coin_active        = False
                    self._send("DISABLE_COIN_MODE")
                    with self._coin_lock:
                        self._coin_credit  = 0
                        self._coin_inserts = []
                    self._start_dispensing(method="Coin")
                elif now - self._coin_session_start >= COIN_SESSION_SECS:
                    self._coin_active = False
                    self._send("DISABLE_COIN_MODE")
                    with self._coin_lock:
                        self._coin_credit  = 0
                        self._coin_inserts = []
                    self.state = State.HOME
                    self._mark_dirty()

            elif s == State.BILL_LOADING:
                self._screen_bill_loading()
                if now - self._bill_load_start >= BILL_LOAD_SECS:
                    self._bill_active        = True
                    self._bill_payment_ready = False
                    self._bill_session_start = now
                    self.state = State.BILL
                    self._mark_dirty()

            elif s == State.BILL:
                self._screen_bill()
                if self._bill_payment_ready:
                    self._bill_payment_ready = False
                    self._bill_active        = False
                    self._send("DISABLE_BILL_MODE")
                    with self._bill_lock:
                        self._bill_credit = 0
                    self._start_dispensing(method="Bill Acceptor")
                elif now - self._bill_session_start >= BILL_SESSION_SECS:
                    self._bill_active = False
                    self._send("DISABLE_BILL_MODE")
                    with self._bill_lock:
                        self._bill_credit = 0
                    self.state = State.HOME
                    self._mark_dirty()

            elif s == State.GENERATING:
                self._screen_generating()
                if now - self._generating_start > QR_GENERATE_TIMEOUT:
                    print("[QR] Generation watchdog — returning home")
                    with self._qr_button_lock:
                        self._qr_button_busy = False
                    self.state = State.HOME
                    self._mark_dirty()

            elif s == State.QR_SCREEN:
                if self._qr_image:
                    self._screen_qr(self._qr_image)
                if now - self._qr_start_time >= QR_PAYMENT_TIMEOUT:
                    self._handle_qr_back()

            elif s == State.NO_INTERNET:
                self._screen_no_internet()
                if now - self._no_internet_start >= NO_INTERNET_TIMEOUT:
                    self.state = State.HOME
                    self._mark_dirty()

            elif s == State.SUCCESS:
                if self._dirty:
                    self._screen_success()
                if now - self._success_start >= SUCCESS_SPLASH_SECS:
                    self._dispense_stage = 1
                    self._stage_start    = now
                    self._send("DISPENSE_LEFT")
                    self.state = State.DISPENSING
                    self._mark_dirty()

            elif s == State.DISPENSING:
                stage = self._dispense_stage

                if self._jam_detected and stage in (1, 2, 3, 4, 5):
                    self._jam_detected = False
                    self._jam_cleared  = False
                    self.state = State.JAMMED
                    self._mark_dirty()
                    time.sleep(LOOP_SLEEP)
                    _prev_state = s
                    continue

                if self._dirty:
                    self._screen_dispensing(stage)

                if stage == 1:
                    if self._lfoot_done:
                        self._lfoot_done     = False
                        self._dispense_stage = 2
                        self._stage_start    = now
                        self._mark_dirty()

                elif stage == 2:
                    if self._lwear_done:
                        self._lwear_done     = False
                        self._dispense_stage = 3
                        self._stage_start    = now
                        self._mark_dirty()

                elif stage == 3:
                    if self._left_op_done:
                        if self._stock_poll_due(PRE_RIGHT_POLL_SECS):
                            self._poll_stock()
                        if not self._stock_check_pending:
                            if self._stock_status is True:
                                self._left_op_done   = False
                                self._dispense_stage = 4
                                self._stage_start    = now
                                self._send("DISPENSE_RIGHT")
                                self._mark_dirty()
                            elif self._stock_status is False:
                                self._left_op_done = False
                                self.state = State.STOCK_EMPTY
                                self._mark_dirty()

                elif stage == 4:
                    if self._rfoot_done:
                        self._rfoot_done     = False
                        self._dispense_stage = 5
                        self._stage_start    = now
                        self._mark_dirty()

                elif stage == 5:
                    if self._rwear_done:
                        self._rwear_done     = False
                        self._dispense_stage = 6
                        self._stage_start    = now
                        self._mark_dirty()

                elif stage == 6:
                    if (now - self._stage_start) >= 1.5:
                        self._dispense_stage = 7
                        self._stage_start    = now
                        self._mark_dirty()

                elif stage == 7:
                    if self._operation_done:
                        self._operation_done = False
                        self._dispense_stage = 8
                        self._stage_start    = now
                        self._mark_dirty()

                elif stage == 8:
                    if (now - self._stage_start) >= 3.0:
                        self._poll_stock()
                        self.state = State.HOME
                        self._mark_dirty()

            _prev_state = s
            time.sleep(LOOP_SLEEP)


if __name__ == "__main__":
    print("RSC Vendo  |  Rain Shoe Cover Dispenser  |  Pi 3B + Arduino")
    print()
    print(f"[ASSET] Looking for assets in: {ASSETS}")
    for label, path in [
        ("1-coin",  COIN_ASSET_PATHS[100]),
        ("5-coin",  COIN_ASSET_PATHS[500]),
        ("10-coin", COIN_ASSET_PATHS[1000]),
        ("20-coin", COIN_ASSET_PATHS[2000]),
        ("20-bill", BILL_20_ASSET_PATH),
        ("GCash",   GCASH_LOGO_PATH),
        ("Maya",    MAYA_LOGO_PATH),
    ]:
        status = "OK" if os.path.exists(path) else "MISSING"
        print(f"  [{status}] {label}: {path}")
    print()
    print("[CONFIG] Checking PayMongo key...")
    try:
        get_paymongo_secret_key()
        print("[CONFIG] OK  PAYMONGO_SECRET_KEY found and valid.")
    except EnvironmentError as e:
        print(f"[CONFIG] X  Missing key: {e}")
        print("[CONFIG]    Set it with:  export PAYMONGO_SECRET_KEY=sk_live_...")
        print("[CONFIG]    QR payment button will show a config error until the key is set.")
    except ValueError as e:
        print(f"[CONFIG] X  Malformed key: {e}")
    print()
    VendoApp()