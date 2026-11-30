"""Windows desktop client. Run with python -m apps.windows from the checkout."""
import argparse
import math
from pathlib import Path
from queue import Empty
from time import monotonic
import tkinter as tk
from tkinter import messagebox, ttk

from .worker import Worker


STAGES = {
    "discovering": "正在查找 USB 设备…",
    "trust_and_developer_mode": "正在检查信任和开发者模式…",
    "checking_image": "正在检查开发镜像…",
    "preparing_image": "正在下载开发镜像…",
    "mounting_image": "正在挂载开发镜像…",
    "opening_tunnel": "正在打开设备隧道…",
    "opening_location_service": "正在连接定位服务…",
    "retrying": "正在重新连接…",
    "recovering": "正在清理上次未结束的定位会话…",
    "stopping": "正在发送还原请求…",
}


class Window:
    def __init__(self, root, *, preview):
        self.root = root
        self.preview = preview
        self.worker = None
        self.pending = None
        self.session = None
        self.devices = []
        self.closing = False
        self.shutdown_deadline = None
        self.worker_error = None
        self.location_sent = False
        self.status = tk.StringVar(value="正在查找设备…")
        self.latitude = tk.StringVar()
        self.longitude = tk.StringVar()

        root.title("虚拟定位 — 模拟预览" if preview else "虚拟定位")
        root.minsize(475, 365)
        root.columnconfigure(0, weight=1)
        logo = Path(__file__).resolve().parents[2] / "assets" / "brand" / "logo-preview.png"
        if logo.is_file():
            self.icon = tk.PhotoImage(file=logo)
            root.iconphoto(True, self.icon)

        panel = ttk.Frame(root, padding=24)
        panel.grid(sticky="nsew")
        panel.columnconfigure(0, weight=1)

        devices = ttk.LabelFrame(panel, text="USB 设备", padding=12)
        devices.grid(row=0, column=0, sticky="ew")
        devices.columnconfigure(0, weight=1)
        self.picker = ttk.Combobox(devices, state="readonly", width=23)
        self.picker.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.picker.bind("<<ComboboxSelected>>", lambda _event: self.update_controls())
        self.refresh_button = ttk.Button(devices, text="刷新", command=self.refresh)
        self.refresh_button.grid(row=0, column=1, padx=(0, 8))
        self.connection_button = ttk.Button(devices, text="连接", command=self.toggle_connection)
        self.connection_button.grid(row=0, column=2)
        if not preview:
            ttk.Label(devices, text="连接 iPhone 后，请解锁、信任此电脑并开启开发者模式。",
                      wraplength=390).grid(row=1, column=0, columnspan=3, sticky="w", pady=(10, 0))

        target = ttk.LabelFrame(panel, text="目标坐标 · WGS84（GPS）", padding=12)
        target.grid(row=1, column=0, sticky="ew", pady=16)
        target.columnconfigure((0, 1), weight=1, uniform="coordinate")
        for column, (label, value) in enumerate((
            ("纬度（−90 至 90）", self.latitude),
            ("经度（−180 至 180）", self.longitude),
        )):
            padding = (0, 6) if column == 0 else (6, 0)
            ttk.Label(target, text=label).grid(row=0, column=column, sticky="w", padx=padding)
            ttk.Entry(target, textvariable=value, width=16).grid(
                row=1, column=column, sticky="ew", padx=padding, pady=(4, 12))
        self.apply_button = ttk.Button(target, text="修改定位", command=self.set_location)
        self.apply_button.grid(row=2, column=0, sticky="ew", padx=(0, 6))
        self.clear_button = ttk.Button(target, text="还原定位", command=lambda: self.send("clear"))
        self.clear_button.grid(row=2, column=1, sticky="ew", padx=(6, 0))

        ttk.Label(panel, textvariable=self.status, wraplength=410, justify="left").grid(
            row=2, column=0, sticky="w")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.update_controls()
        root.after_idle(self.refresh)
        root.after(40, self.poll)

    def update_controls(self):
        action_available = not self.closing and self.shutdown_deadline is None
        idle = action_available and self.pending is None
        connected = self.session is not None
        preparing = action_available and self.pending is not None and self.pending[1] == "prepare"
        can_choose = idle and not connected
        self.picker.configure(state="readonly" if can_choose and self.devices else "disabled")
        self.refresh_button.state(["!disabled"] if can_choose else ["disabled"])
        can_connect = connected or self.picker.current() >= 0
        self.connection_button.configure(text="取消" if preparing else "断开" if connected else "连接")
        self.connection_button.state(["!disabled"] if preparing or (idle and can_connect) else ["disabled"])
        for button in (self.apply_button, self.clear_button):
            button.state(["!disabled"] if idle and connected else ["disabled"])

    def send(self, command, **values):
        try:
            if self.worker is None:
                self.worker = Worker(preview=self.preview)
            request = self.worker.request(command, **values)
        except OSError:
            self.stop_worker("无法启动后台或发送请求，请刷新设备后重试。")
            return
        timeout = 780 if command == "prepare" else 45
        self.pending = request, command, monotonic() + timeout
        self.update_controls()

    def refresh(self):
        self.status.set("正在查找 USB 设备…")
        self.send("discover")

    def toggle_connection(self):
        if self.pending is not None:
            self.status.set("正在取消连接…")
            self.send("cancel")
        elif self.session is not None:
            self.status.set("正在断开设备…")
            self.send("disconnect")
        elif (index := self.picker.current()) >= 0:
            self.status.set("正在连接设备…")
            self.send("prepare", deviceId=self.devices[index]["id"])

    def set_location(self):
        try:
            latitude, longitude = float(self.latitude.get()), float(self.longitude.get())
        except ValueError:
            self.status.set("请输入十进制经纬度。")
            return
        if not (math.isfinite(latitude) and math.isfinite(longitude)
                and -90 <= latitude <= 90 and -180 <= longitude <= 180):
            self.status.set("纬度须在 −90 至 90 之间，经度须在 −180 至 180 之间。")
            return
        self.location_sent = True
        self.status.set("正在发送定位…")
        self.send("setLocation", sessionId=self.session, latitude=latitude, longitude=longitude)

    def poll(self):
        if self.worker is not None:
            while True:
                try:
                    message = self.worker.messages.get_nowait()
                except Empty:
                    break
                if isinstance(message, int):
                    self.worker.close_input()
                    self.worker = self.pending = self.session = self.shutdown_deadline = None
                    if self.closing:
                        if message and self.location_sent and not self.preview:
                            self.warn_recovery()
                        self.root.destroy()
                        return
                    self.show_devices([])
                    self.status.set(self.worker_error or "后台已退出，请刷新设备后重试。")
                    self.worker_error = None
                    self.update_controls()
                    break
                if self.shutdown_deadline is None:
                    self.receive(message)
        now = monotonic()
        if self.shutdown_deadline is not None and now >= self.shutdown_deadline:
            try:
                self.worker.process.kill()
            except ProcessLookupError:
                pass
            self.shutdown_deadline = float("inf")
        elif self.pending is not None and now >= self.pending[2]:
            self.stop_worker("后台响应超时，请刷新设备后重试。")
        self.root.after(40, self.poll)

    def show_devices(self, devices):
        self.devices = devices
        self.picker.configure(values=[d.get("name") or f"iPhone USB {i}"
                                      for i, d in enumerate(devices, 1)])
        if devices:
            self.picker.current(0)
        else:
            self.picker.set("")

    def receive(self, message):
        if message.get("event") == "connectionLost":
            self.session = None
            self.show_devices([])
            self.status.set("连接已中断。请重新连接，并在手机上确认定位状态。")
        elif (stage := message.get("stage")) in STAGES and message.get("event") == "stage":
            self.status.set(STAGES[stage])
        elif self.pending is not None and message.get("requestId") == self.pending[0]:
            command = self.pending[1]
            self.pending = None
            self.complete(command, message)
        elif message.get("requestId") is None and message.get("ok") is False:
            self.stop_worker(message["message"])
        self.update_controls()

    def complete(self, command, message):
        if not message["ok"]:
            if command == "discover":
                self.show_devices([])
            if command in ("disconnect", "cancel"):
                self.session = None
                self.show_devices([])
                self.status.set("设备会话已结束，定位状态待确认。请重新连接。")
                return
            self.status.set(message["message"])
            if command == "prepare" and message["errorCode"] == "APPLE_SIGNING_CONSENT_REQUIRED":
                index = self.picker.current()
                if index >= 0 and messagebox.askyesno(
                    "Apple 开发镜像签名",
                    "此 iPhone 需要个性化开发镜像。是否允许这次连接向 Apple 官方服务发送设备硬件标识"
                    "和 nonce，以获取签名？",
                    parent=self.root,
                ):
                    self.status.set("正在准备开发镜像…")
                    self.send("prepare", deviceId=self.devices[index]["id"], allowAppleSigning=True)
            return

        data = message["data"]
        match command:
            case "discover":
                self.show_devices(data["devices"])
                self.status.set("请选择设备并连接。" if self.devices else "未找到 USB iPhone。连接后请刷新。")
            case "prepare":
                self.session = data["sessionId"]
                self.location_sent = False
                self.status.set("模拟设备已连接。" if self.preview else "iPhone 已连接。")
            case "setLocation":
                self.status.set("已发送模拟定位。" if self.preview else data["verification"])
            case "clear":
                self.location_sent = False
                self.status.set("已还原模拟定位。" if self.preview else data["verification"])
            case "disconnect" | "cancel":
                needs_confirmation = self.location_sent and not self.preview
                self.session = None
                self.location_sent = False
                if command == "cancel":
                    self.status.set("已取消连接。")
                elif needs_confirmation:
                    self.status.set("已断开设备，请在手机地图确认定位已恢复。")
                else:
                    self.status.set("已断开设备。")

    def stop_worker(self, error=None):
        self.pending = None
        if self.worker is not None:
            self.worker_error = error
            self.worker.close_input()
            self.shutdown_deadline = monotonic() + 20
            self.status.set("正在关闭后台…")
        elif error:
            self.status.set(error)
        self.update_controls()

    def warn_recovery(self):
        messagebox.showwarning("定位状态待确认", "请重新连接 iPhone，发送还原定位并在手机地图上确认。",
                               parent=self.root)

    def close(self):
        if self.closing:
            return
        self.closing = True
        if self.worker is None:
            if self.location_sent and not self.preview:
                self.warn_recovery()
            self.root.destroy()
        elif self.shutdown_deadline is None:
            self.stop_worker()


def main():
    parser = argparse.ArgumentParser(description="虚拟定位 Windows 桌面客户端")
    parser.add_argument("--preview", action="store_true", help="使用模拟设备预览")
    args = parser.parse_args()
    root = tk.Tk()
    Window(root, preview=args.preview)
    root.mainloop()


if __name__ == "__main__":
    main()
