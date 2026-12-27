"""Use this mock SPSS window to test docking manually on computers without SPSS."""

import tkinter as tk

root = tk.Tk()
root.title("*问卷.sav [数据集1] - IBM SPSS Statistics 数据编辑器（模拟窗口）")
root.geometry("900x620+120+80")
tk.Label(root, text="这是模拟窗口，不是 SPSS。\n拖动、缩放、最小化它，看侧边栏会不会跟着走。", font=("Microsoft YaHei UI", 14)).pack(expand=True)
root.mainloop()
