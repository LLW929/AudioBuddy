import ctypes
import tkinter as tk

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception as exc:
    print("pmv2 fail:", exc)

root = tk.Tk()
root.withdraw()
root.update_idletasks()
print("screenwidth:", root.winfo_screenwidth())
print("screenheight:", root.winfo_screenheight())
print("fpixels 1i:", root.winfo_fpixels("1i"))
print("scaling:", root.tk.call("tk", "scaling"))
root.destroy()