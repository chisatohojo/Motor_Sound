import tkinter as tk
from pathlib import Path
from queue import Empty, Queue
from tkinter import filedialog, simpledialog, ttk

from .library import inspect_song


class LibraryPanel:
    def __init__(self, app, parent):
        self.app, self.store = app, app.library
        self.results = Queue()
        self.search, self.filter, self.name, self.detail = (tk.StringVar(parent) for _ in range(4))
        self.filter.set("すべて")
        self.reverse = False
        self.sort = "title"
        self.recursive = tk.BooleanVar(parent, True)
        bar = ttk.Frame(parent)
        bar.pack(fill="x")
        for title, fn in (("MIDI を追加", self.add_files), ("フォルダを追加", self.add_folder),
                          ("所在を再指定", self.relocate), ("登録を解除", self.remove)):
            ttk.Button(bar, text=title, command=fn).pack(side="left", padx=(0, 4))
        ttk.Checkbutton(bar, text="サブフォルダ", variable=self.recursive).pack(side="left")
        tools = ttk.Frame(parent)
        tools.pack(fill="x", pady=6)
        ttk.Label(tools, text="検索").pack(side="left")
        ttk.Entry(tools, textvariable=self.search, width=23).pack(side="left", padx=6)
        self.search.trace_add("write", lambda *_: self.refresh())
        picker = ttk.Combobox(tools, textvariable=self.filter, values=("すべて", "お気に入り", "最近", "サンプル"),
                              width=12, state="readonly")
        picker.pack(side="left")
        picker.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        ttk.Button(tools, text="お気に入り切替", command=self.favorite).pack(side="left", padx=5)
        ttk.Button(tools, text="選択曲を開く", command=self.open_song, style="Primary.TButton").pack(side="right")
        body = ttk.Panedwindow(parent, orient="horizontal")
        body.pack(fill="both", expand=True)
        left, right = ttk.Frame(body), ttk.Frame(body, padding=(8, 0))
        body.add(left, weight=4)
        body.add(right, weight=2)
        columns = (("title", "楽曲", 165), ("file", "ファイル", 126), ("time", "時間", 65),
                   ("type", "Type", 40), ("state", "所在", 65))
        self.table = ttk.Treeview(left, columns=tuple(c[0] for c in columns), show="headings", selectmode="browse")
        for key, title, width in columns:
            self.table.heading(key, text=title, command=lambda k=key: self.sort_by(k))
            self.table.column(key, width=width, minwidth=34)
        scroll = ttk.Scrollbar(left, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        self.table.bind("<Double-1>", lambda _: self.open_song())
        self.table.bind("<<TreeviewSelect>>", lambda _: self.show_detail())
        ttk.Label(parent, textvariable=self.detail, wraplength=850, justify="left").pack(fill="x", pady=(6, 0))

        ttk.Label(right, text="プレイリスト").pack(anchor="w")
        names = ttk.Frame(right)
        names.pack(fill="x", pady=4)
        self.picker = ttk.Combobox(names, textvariable=self.name, state="readonly", width=15)
        self.picker.pack(side="left", fill="x", expand=True)
        self.picker.bind("<<ComboboxSelected>>", lambda _: self.refresh_queue())
        ttk.Button(names, text="新規", command=self.create).pack(side="right", padx=3)
        self.queue = tk.Listbox(right, bg="#111822", fg="#ebf2fa", selectbackground="#245a64",
                                borderwidth=0, exportselection=False, height=6)
        self.queue.pack(fill="both", expand=True)
        for buttons in (
            (("曲を追加", self.enqueue), ("曲を外す", lambda: self.edit_queue(0)),
             ("↑", lambda: self.edit_queue(-1)), ("↓", lambda: self.edit_queue(1))),
            (("名前変更", self.rename), ("一覧を解除", self.delete_list)),
        ):
            row = ttk.Frame(right)
            row.pack(fill="x", pady=2)
            for title, fn in buttons:
                ttk.Button(row, text=title, command=fn).pack(side="left", padx=(0, 3))
        ttk.Button(right, text="連続再生を開始", command=self.play, style="Primary.TButton").pack(anchor="w", pady=4)
        self.refresh()
        self.submit(list(app.library.samples.glob("*.mid")), quiet=True)

    def selected(self):
        return next(iter(self.table.selection()), None)

    def sort_by(self, key):
        self.reverse = not self.reverse if self.sort == key else False
        self.sort = key
        self.refresh()

    def refresh(self):
        selected = self.selected()
        self.table.delete(*self.table.get_children())
        term = self.search.get().casefold().strip()
        filter_name = self.filter.get()
        keys = self.store.data["recent"] if filter_name == "最近" else list(self.store.songs)
        entries = []
        for key in keys:
            item = self.store.songs.get(key)
            if item is None or (filter_name == "お気に入り" and not item.get("favorite")) or (
                    filter_name == "サンプル" and not item.get("sample")):
                continue
            path = self.store.path_for(key)
            if term not in f"{item['title']} {path.name}".casefold():
                continue
            info = item["info"]
            values = ("★ " + item["title"] if item.get("favorite") else item["title"],
                      path.name, self.app.format_time(info.get("us", 0)), info.get("format", "—"),
                      "あり" if path.is_file() else "未検出")
            sort_values = dict(zip(("title", "file", "time", "type", "state"), values))
            sort_values["time"] = info.get("us", 0)
            entries.append((sort_values[self.sort], key, values))
        if filter_name != "最近":
            entries.sort(reverse=self.reverse)
        for _, key, values in entries:
            self.table.insert("", "end", iid=key, values=values)
        if selected and self.table.exists(selected):
            self.table.selection_set(selected)
        self.refresh_queue()

    def show_detail(self):
        key = self.selected()
        if key:
            entry = self.store.songs[key]
            info = entry["info"]
            self.detail.set(f"{self.store.path_for(key)}\n{info.get('tracks', 0)} トラック · {info.get('channels', 0)} ch · "
                            f"{info.get('bpm', 0)} BPM（テンポ点 {len(info.get('tempos', []))}） · {info.get('notes', 0)} 音符 · "
                            f"最大 {info.get('polyphony', 0)} 音 · 打楽器 {info.get('percussion', 0)} 音符")

    def save(self):
        try:
            self.store.save()
        except OSError as exc:
            self.app.show_error(str(exc))
        self.refresh()

    def submit(self, paths, replace_key=None, quiet=False):
        def collect():
            result, errors = [], []
            try:
                for path in paths() if callable(paths) else paths:
                    try:
                        result.append(inspect_song(path))
                    except (OSError, ValueError) as exc:
                        errors.append(str(exc))
            except OSError as exc:
                errors.append(str(exc))
            self.results.put((result, errors, replace_key, quiet))
        self.app.library_scan.submit(collect)

    def poll(self):
        try:
            results, errors, key, quiet = self.results.get_nowait()
        except Empty:
            return
        for path, title, info in results:
            try:
                self.store.register(path, title, info, replace_key=key)
            except ValueError as exc:
                errors.append(str(exc))
        if results:
            self.save()
        if errors and not quiet:
            self.app.show_error(f"{len(errors)} 件を登録できませんでした。{errors[0]}")
            for error in errors[1:]:
                self.app.append_log(error)

    def add_files(self):
        paths = filedialog.askopenfilenames(filetypes=[("MIDI", "*.mid *.midi")])
        if paths:
            self.submit(tuple(map(Path, paths)))

    def add_folder(self):
        folder = filedialog.askdirectory()
        if folder:
            recursive = self.recursive.get()
            def paths():
                directory = Path(folder)
                items = directory.rglob("*") if recursive else directory.iterdir()
                return (p for p in items if p.suffix.lower() in (".mid", ".midi") and p.is_file())
            self.submit(paths)

    def relocate(self):
        key = self.selected()
        if key:
            path = filedialog.askopenfilename(filetypes=[("MIDI", "*.mid *.midi")])
            if path:
                self.submit((Path(path),), key)

    def remove(self):
        key = self.selected()
        if key:
            self.store.unregister(key)
            self.detail.set("")
            self.save()

    def favorite(self):
        key = self.selected()
        if key:
            item = self.store.songs[key]
            item["favorite"] = not item.get("favorite")
            self.save()

    def open_song(self):
        key = self.selected()
        if key:
            self.app.load(self.store.path_for(key))
            self.app.tabs.select(self.app.home)

    def refresh_queue(self):
        names = tuple(self.store.playlists)
        self.picker.configure(values=names)
        if self.name.get() not in names:
            self.name.set(next(iter(names), ""))
        self.queue.delete(0, "end")
        for key in self.store.playlists.get(self.name.get(), []):
            if key in self.store.songs:
                self.queue.insert("end", self.store.songs[key]["title"])

    def create(self):
        name = simpledialog.askstring("新規プレイリスト", "名前", parent=self.app.root)
        if name and name.strip() and name.strip() not in self.store.playlists:
            self.store.playlists[name.strip()] = []
            self.name.set(name.strip())
            self.save()

    def enqueue(self):
        key, name = self.selected(), self.name.get()
        if key and name in self.store.playlists:
            self.store.playlists[name].append(key)
            self.save()

    def edit_queue(self, direction):
        items = self.store.playlists.get(self.name.get(), [])
        selected = self.queue.curselection()
        if not selected:
            return
        i = selected[0]
        if direction == 0:
            items.pop(i)
        elif 0 <= i + direction < len(items):
            items[i], items[i + direction] = items[i + direction], items[i]
            i += direction
        self.save()
        self.queue.selection_set(i)

    def rename(self):
        old = self.name.get()
        if old:
            name = simpledialog.askstring("プレイリスト名の変更", "名前", initialvalue=old, parent=self.app.root)
            if name and name.strip() and name.strip() not in self.store.playlists:
                self.store.playlists[name.strip()] = self.store.playlists.pop(old)
                self.name.set(name.strip())
                self.save()

    def delete_list(self):
        if self.name.get() in self.store.playlists:
            del self.store.playlists[self.name.get()]
            self.save()

    def play(self):
        self.app.start_playlist(tuple(self.store.playlists.get(self.name.get(), [])))
