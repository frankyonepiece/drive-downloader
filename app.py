#!/usr/bin/env python3
"""
Google Drive – resumable chunked downloader with macOS-style GUI
"""
import os
import json
import pickle
import requests
import re
import threading
import sqlite3
from datetime import datetime
from tkinter import *
from tkinter import ttk, messagebox, filedialog
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
CHUNK_SIZE = 256 * 1024
TOKEN_FILE = "token.pickle"
CREDS_FILE = "credentials.json"
DB_FILE = "download_history.db"


class DownloadHistory:
    def __init__(self):
        self.init_database()
    
    def init_database(self):
        """Initialize SQLite database"""
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS downloads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_id TEXT NOT NULL,
                file_name TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                download_path TEXT NOT NULL,
                status TEXT NOT NULL,
                progress REAL DEFAULT 0,
                downloaded_bytes INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        conn.commit()
        conn.close()
    
    def add_download(self, file_id, file_name, file_size, download_path, status="pending"):
        """Add a new download to history"""
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO downloads 
            (file_id, file_name, file_size, download_path, status, progress, downloaded_bytes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (file_id, file_name, file_size, download_path, status, 0, 0))
        conn.commit()
        download_id = cursor.lastrowid
        conn.close()
        return download_id
    
    def update_download(self, file_id, status=None, progress=None, downloaded_bytes=None):
        """Update download status and progress"""
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        
        updates = []
        params = []
        
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        
        if progress is not None:
            updates.append("progress = ?")
            params.append(progress)
        
        if downloaded_bytes is not None:
            updates.append("downloaded_bytes = ?")
            params.append(downloaded_bytes)
        
        updates.append("updated_at = CURRENT_TIMESTAMP")
        
        if updates:
            query = f"UPDATE downloads SET {', '.join(updates)} WHERE file_id = ?"
            params.append(file_id)
            cursor.execute(query, params)
        
        conn.commit()
        conn.close()
    
    def get_all_downloads(self):
        """Get all downloads sorted by most recent"""
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM downloads 
            ORDER BY updated_at DESC
        ''')
        downloads = cursor.fetchall()
        conn.close()
        return downloads
    
    def get_download_by_file_id(self, file_id):
        """Get download by file ID"""
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM downloads WHERE file_id = ? ORDER BY updated_at DESC LIMIT 1
        ''', (file_id,))
        download = cursor.fetchone()
        conn.close()
        return download
    
    def delete_download(self, download_id):
        """Delete a download from history"""
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('DELETE FROM downloads WHERE id = ?', (download_id,))
        conn.commit()
        conn.close()


class GoogleDriveDownloaderGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Google Drive Downloader")
        self.root.geometry("900x650")  # Increased width for history panel
        self.root.resizable(True, True)
        
        # macOS-style colors
        self.bg_color = "#f5f5f7"
        self.card_color = "#ffffff"
        self.accent_color = "#007aff"
        self.text_color = "#1d1d1f"
        self.secondary_text = "#86868b"
        self.success_color = "#34c759"
        self.error_color = "#ff3b30"
        self.warning_color = "#ff9500"
        
        self.root.configure(bg=self.bg_color)
        
        self.service = None
        self.current_download = None
        self.download_thread = None
        self.download_active = False
        self.stop_download_flag = False
        self.download_history = DownloadHistory()
        
        self.setup_ui()
        self.authenticate()
        self.load_download_history()
    
    def setup_ui(self):
        # Main container with two columns
        main_container = Frame(self.root, bg=self.bg_color)
        main_container.pack(fill=BOTH, expand=True, padx=20, pady=20)
        
        # Left column - Download controls
        left_frame = Frame(main_container, bg=self.bg_color)
        left_frame.pack(side=LEFT, fill=BOTH, expand=True, padx=(0, 10))
        
        # Right column - Download history
        right_frame = Frame(main_container, bg=self.bg_color, width=300)
        right_frame.pack(side=RIGHT, fill=Y, padx=(10, 0))
        right_frame.pack_propagate(False)
        
        self.setup_download_ui(left_frame)
        self.setup_history_ui(right_frame)
    
    def setup_download_ui(self, parent):
        # Title bar
        title_frame = Frame(parent, bg=self.bg_color, pady=20)
        title_frame.pack(fill=X)
        
        title = Label(
            title_frame,
            text="Google Drive Downloader",
            font=("SF Pro Display", 24, "bold"),
            bg=self.bg_color,
            fg=self.text_color
        )
        title.pack()
        
        subtitle = Label(
            title_frame,
            text="Download files with resume capability",
            font=("SF Pro Text", 12),
            bg=self.bg_color,
            fg=self.secondary_text
        )
        subtitle.pack()
        
        # Main content card
        content_frame = Frame(parent, bg=self.card_color, relief=FLAT)
        content_frame.pack(fill=BOTH, expand=True, pady=(0, 10))
        
        # Add padding inside card
        inner_frame = Frame(content_frame, bg=self.card_color, padx=25, pady=25)
        inner_frame.pack(fill=BOTH, expand=True)
        
        # File selection section
        selection_label = Label(
            inner_frame,
            text="Select File",
            font=("SF Pro Display", 16, "bold"),
            bg=self.card_color,
            fg=self.text_color,
            anchor=W
        )
        selection_label.pack(fill=X, pady=(0, 15))
        
        # Buttons frame
        buttons_frame = Frame(inner_frame, bg=self.card_color)
        buttons_frame.pack(fill=X, pady=(0, 20))
        
        self.browse_btn = self.create_button(
            buttons_frame,
            "📁 Browse My Files",
            self.browse_files,
            primary=True
        )
        self.browse_btn.pack(side=LEFT, padx=(0, 10))
        
        self.url_btn = self.create_button(
            buttons_frame,
            "🔗 Enter URL/ID",
            self.enter_url
        )
        self.url_btn.pack(side=LEFT)
        
        # File info section
        self.info_frame = Frame(inner_frame, bg="#f9f9f9", relief=FLAT)
        self.info_frame.pack(fill=X, pady=(0, 20))
        self.info_frame.pack_forget()  # Hidden initially
        
        info_inner = Frame(self.info_frame, bg="#f9f9f9", padx=15, pady=15)
        info_inner.pack(fill=BOTH, expand=True)
        
        self.file_name_label = Label(
            info_inner,
            text="",
            font=("SF Pro Text", 13, "bold"),
            bg="#f9f9f9",
            fg=self.text_color,
            anchor=W
        )
        self.file_name_label.pack(fill=X)
        
        self.file_size_label = Label(
            info_inner,
            text="",
            font=("SF Pro Text", 11),
            bg="#f9f9f9",
            fg=self.secondary_text,
            anchor=W
        )
        self.file_size_label.pack(fill=X, pady=(5, 0))
        
        # Download location
        location_frame = Frame(inner_frame, bg=self.card_color)
        location_frame.pack(fill=X, pady=(0, 15))
        
        location_label = Label(
            location_frame,
            text="Save to:",
            font=("SF Pro Text", 12),
            bg=self.card_color,
            fg=self.text_color
        )
        location_label.pack(side=LEFT, padx=(0, 10))
        
        self.location_var = StringVar(value=os.path.expanduser("~/Downloads"))
        self.location_entry = Entry(
            location_frame,
            textvariable=self.location_var,
            font=("SF Pro Text", 11),
            relief=FLAT,
            bg="#f5f5f5",
            fg=self.text_color
        )
        self.location_entry.pack(side=LEFT, fill=X, expand=True, padx=(0, 10), ipady=6)
        
        browse_location_btn = self.create_small_button(
            location_frame,
            "Browse...",
            self.browse_location
        )
        browse_location_btn.pack(side=LEFT)
        
        # Progress section
        progress_frame = Frame(inner_frame, bg=self.card_color)
        progress_frame.pack(fill=X, pady=(0, 15))
        
        self.progress_label = Label(
            progress_frame,
            text="Ready to download",
            font=("SF Pro Text", 11),
            bg=self.card_color,
            fg=self.secondary_text,
            anchor=W
        )
        self.progress_label.pack(fill=X, pady=(0, 8))
        
        self.progress_bar = ttk.Progressbar(
            progress_frame,
            mode='determinate',
            length=300
        )
        self.progress_bar.pack(fill=X)
        
        self.percentage_label = Label(
            progress_frame,
            text="0%",
            font=("SF Pro Text", 13, "bold"),
            bg=self.card_color,
            fg=self.accent_color,
            anchor=E
        )
        self.percentage_label.pack(fill=X, pady=(5, 0))
        
        # Download button
        button_frame = Frame(inner_frame, bg=self.card_color)
        button_frame.pack(fill=X, pady=(10, 0))
        
        self.download_btn = self.create_button(
            button_frame,
            "⬇ Start Download",
            self.start_download,
            primary=True,
            large=True
        )
        self.download_btn.pack(fill=X, pady=(0, 10))
        self.download_btn.config(state=DISABLED)
        
        # Stop button
        self.stop_btn = self.create_button(
            button_frame,
            "⏸ Stop Download",
            self.stop_download,
            primary=False,
            large=True
        )
        self.stop_btn.pack(fill=X)
        self.stop_btn.config(state=DISABLED)
        self.stop_btn.pack_forget()  # Hidden initially
        
        # Status bar
        self.status_label = Label(
            parent,
            text="Please authenticate with Google Drive",
            font=("SF Pro Text", 10),
            bg=self.bg_color,
            fg=self.secondary_text,
            anchor=W,
            pady=10
        )
        self.status_label.pack(fill=X, side=BOTTOM)
    
    def setup_history_ui(self, parent):
        """Setup the download history panel"""
        history_frame = Frame(parent, bg=self.card_color, relief=FLAT)
        history_frame.pack(fill=BOTH, expand=True)
        
        # History header
        header_frame = Frame(history_frame, bg=self.card_color, padx=20, pady=15)
        header_frame.pack(fill=X)
        
        Label(
            header_frame,
            text="Download History",
            font=("SF Pro Display", 16, "bold"),
            bg=self.card_color,
            fg=self.text_color
        ).pack(side=LEFT)
        
        # Refresh button
        refresh_btn = Button(
            header_frame,
            text="🔄",
            font=("SF Pro Text", 12),
            command=self.load_download_history,
            bg=self.card_color,
            fg=self.secondary_text,
            relief=FLAT,
            cursor="hand2"
        )
        refresh_btn.pack(side=RIGHT)
        
        # History list with scrollbar
        list_frame = Frame(history_frame, bg=self.card_color)
        list_frame.pack(fill=BOTH, expand=True, padx=10, pady=(0, 10))
        
        # Create treeview for history
        columns = ("name", "status", "progress")
        self.history_tree = ttk.Treeview(
            list_frame, 
            columns=columns, 
            show="tree headings",
            height=15
        )
        
        # Configure columns
        self.history_tree.heading("#0", text="File")
        self.history_tree.column("#0", width=150, minwidth=150)
        
        self.history_tree.heading("name", text="Name")
        self.history_tree.column("name", width=120, minwidth=120)
        
        self.history_tree.heading("status", text="Status")
        self.history_tree.column("status", width=80, minwidth=80)
        
        self.history_tree.heading("progress", text="Progress")
        self.history_tree.column("progress", width=60, minwidth=60)
        
        # Scrollbar
        scrollbar = ttk.Scrollbar(list_frame, orient=VERTICAL, command=self.history_tree.yview)
        self.history_tree.configure(yscrollcommand=scrollbar.set)
        
        # Pack treeview and scrollbar
        self.history_tree.pack(side=LEFT, fill=BOTH, expand=True)
        scrollbar.pack(side=RIGHT, fill=Y)
        
        # Context menu for history items
        self.history_menu = Menu(self.root, tearoff=0)
        self.history_menu.add_command(label="Resume Download", command=self.resume_from_history)
        self.history_menu.add_command(label="Open File Location", command=self.open_file_location)
        self.history_menu.add_separator()
        self.history_menu.add_command(label="Remove from History", command=self.remove_from_history)
        
        self.history_tree.bind("<Button-3>", self.show_history_menu)
        self.history_tree.bind("<Double-1>", self.on_history_double_click)
    
    def show_history_menu(self, event):
        """Show context menu for history items"""
        item = self.history_tree.identify_row(event.y)
        if item:
            self.history_tree.selection_set(item)
            self.history_menu.post(event.x_root, event.y_root)
    
    def on_history_double_click(self, event):
        """Handle double click on history item"""
        item = self.history_tree.selection()
        if item:
            self.resume_from_history()
    
    def resume_from_history(self):
        """Resume download from history item"""
        item = self.history_tree.selection()
        if not item:
            return
        
        item = item[0]
        values = self.history_tree.item(item, "values")
        file_name = values[0] if values else ""
        
        # Find the download in database
        downloads = self.download_history.get_all_downloads()
        for download in downloads:
            if download[2] == file_name:  # file_name is at index 2
                file_id = download[1]
                
                # Fetch file details from Google Drive
                def fetch_file():
                    try:
                        self.update_status("🔎 Fetching file details...")
                        file_meta = self.service.files().get(
                            fileId=file_id,
                            fields="id, name, size, mimeType"
                        ).execute()
                        
                        self.current_download = file_meta
                        self.root.after(0, self.display_file_info)
                        self.update_status("✅ File loaded from history")
                        
                        # Set download location from history
                        download_path = download[4]  # download_path is at index 4
                        download_dir = os.path.dirname(download_path)
                        self.location_var.set(download_dir)
                        
                    except Exception as e:
                        self.update_status("❌ Failed to fetch file", error=True)
                        messagebox.showerror("Error", f"Failed to fetch file: {str(e)}")
                
                threading.Thread(target=fetch_file, daemon=True).start()
                break
    
    def open_file_location(self):
        """Open file location in file explorer"""
        item = self.history_tree.selection()
        if not item:
            return
        
        item = item[0]
        values = self.history_tree.item(item, "values")
        file_name = values[0] if values else ""
        
        downloads = self.download_history.get_all_downloads()
        for download in downloads:
            if download[2] == file_name:
                download_path = download[4]
                download_dir = os.path.dirname(download_path)
                
                if os.path.exists(download_dir):
                    os.startfile(download_dir) if os.name == 'nt' else os.system(f'open "{download_dir}"')
                else:
                    messagebox.showwarning("Not Found", "Download directory no longer exists.")
                break
    
    def remove_from_history(self):
        """Remove selected item from history"""
        item = self.history_tree.selection()
        if not item:
            return
        
        item = item[0]
        values = self.history_tree.item(item, "values")
        file_name = values[0] if values else ""
        
        if messagebox.askyesno("Confirm", f"Remove '{file_name}' from history?"):
            downloads = self.download_history.get_all_downloads()
            for download in downloads:
                if download[2] == file_name:
                    self.download_history.delete_download(download[0])
                    break
            
            self.load_download_history()
    
    def load_download_history(self):
        """Load and display download history"""
        self.history_tree.delete(*self.history_tree.get_children())
        
        downloads = self.download_history.get_all_downloads()
        for download in downloads:
            download_id, file_id, file_name, file_size, download_path, status, progress, downloaded_bytes, created_at, updated_at = download
            
            # Determine status color and icon
            status_icon = "⏳"
            status_color = self.secondary_text
            
            if status == "completed":
                status_icon = "✅"
                status_color = self.success_color
            elif status == "downloading":
                status_icon = "⬇️"
                status_color = self.accent_color
            elif status == "paused":
                status_icon = "⏸️"
                status_color = self.warning_color
            elif status == "error":
                status_icon = "❌"
                status_color = self.error_color
            
            # Truncate long file names
            display_name = file_name[:20] + "..." if len(file_name) > 23 else file_name
            
            item = self.history_tree.insert("", "end", text=display_name, values=(
                file_name,
                f"{status_icon} {status}",
                f"{progress:.1f}%"
            ))
            
            # Color code based on status
            self.history_tree.set(item, "status", f"{status_icon} {status}")
    
    def create_button(self, parent, text, command, primary=False, large=False):
        if primary:
            bg = self.accent_color
            fg = "white"
            active_bg = "#0051d5"
        else:
            bg = "#e5e5e7"
            fg = self.text_color
            active_bg = "#d1d1d6"
        
        font_size = 14 if large else 12
        pady = 12 if large else 8
        
        btn = Button(
            parent,
            text=text,
            command=command,
            font=("SF Pro Text", font_size, "bold" if primary else "normal"),
            bg=bg,
            fg=fg,
            activebackground=active_bg,
            activeforeground=fg,
            relief=FLAT,
            cursor="hand2",
            padx=20,
            pady=pady
        )
        return btn
    
    def create_small_button(self, parent, text, command):
        btn = Button(
            parent,
            text=text,
            command=command,
            font=("SF Pro Text", 10),
            bg="#e5e5e7",
            fg=self.text_color,
            activebackground="#d1d1d6",
            relief=FLAT,
            cursor="hand2",
            padx=12,
            pady=5
        )
        return btn
    
    def authenticate(self):
        def auth_thread():
            try:
                if not os.path.exists(CREDS_FILE):
                    self.update_status(f"❌ {CREDS_FILE} not found", error=True)
                    messagebox.showerror(
                        "Missing Credentials",
                        f"{CREDS_FILE} not found. Please add your Google OAuth credentials file."
                    )
                    return
                
                creds = self.get_creds()
                self.service = build("drive", "v3", credentials=creds)
                self.update_status("✅ Connected to Google Drive")
                self.root.after(0, lambda: self.enable_buttons())
            except Exception as e:
                self.update_status(f"❌ Authentication failed: {str(e)}", error=True)
                messagebox.showerror("Authentication Error", str(e))
        
        threading.Thread(target=auth_thread, daemon=True).start()
    
    def get_creds(self):
        creds = None
        if os.path.exists(TOKEN_FILE):
            with open(TOKEN_FILE, "rb") as token:
                creds = pickle.load(token)
        
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(CREDS_FILE, SCOPES)
                creds = flow.run_local_server(port=0)
            with open(TOKEN_FILE, "wb") as token:
                pickle.dump(creds, token)
        return creds
    
    def enable_buttons(self):
        self.browse_btn.config(state=NORMAL)
        self.url_btn.config(state=NORMAL)
    
    def browse_files(self):
        if not self.service:
            messagebox.showwarning("Not Connected", "Please wait for authentication to complete.")
            return
        
        def fetch_files():
            try:
                self.update_status("📡 Fetching your files...")
                results = self.service.files().list(
                    pageSize=100,
                    fields="files(id, name, size, mimeType)",
                    orderBy="name",
                    q="trashed=false"
                ).execute()
                files = results.get("files", [])
                
                if not files:
                    self.update_status("No files found")
                    messagebox.showinfo("No Files", "No files found in your Google Drive.")
                    return
                
                self.root.after(0, lambda: self.show_file_selector(files))
            except Exception as e:
                self.update_status(f"Error: {str(e)}", error=True)
                messagebox.showerror("Error", f"Failed to fetch files: {str(e)}")
        
        threading.Thread(target=fetch_files, daemon=True).start()
    
    def show_file_selector(self, files):
        selector = Toplevel(self.root)
        selector.title("Select File")
        selector.geometry("600x500")
        selector.configure(bg=self.bg_color)
        
        # Make it modal
        selector.transient(self.root)
        selector.grab_set()
        
        Label(
            selector,
            text="Select a file to download",
            font=("SF Pro Display", 16, "bold"),
            bg=self.bg_color,
            fg=self.text_color
        ).pack(pady=20)
        
        # Listbox with scrollbar
        list_frame = Frame(selector, bg=self.card_color)
        list_frame.pack(fill=BOTH, expand=True, padx=20, pady=(0, 20))
        
        scrollbar = Scrollbar(list_frame)
        scrollbar.pack(side=RIGHT, fill=Y)
        
        listbox = Listbox(
            list_frame,
            font=("SF Pro Text", 11),
            yscrollcommand=scrollbar.set,
            relief=FLAT,
            bg=self.card_color,
            fg=self.text_color,
            selectmode=SINGLE,
            highlightthickness=0
        )
        listbox.pack(fill=BOTH, expand=True)
        scrollbar.config(command=listbox.yview)
        
        for f in files:
            size = int(f.get('size', 0))
            size_str = self.format_size(size)
            listbox.insert(END, f"{f['name']} ({size_str})")
        
        def on_select():
            selection = listbox.curselection()
            if selection:
                self.current_download = files[selection[0]]
                self.display_file_info()
                selector.destroy()
        
        btn_frame = Frame(selector, bg=self.bg_color)
        btn_frame.pack(pady=(0, 20))
        
        select_btn = self.create_button(btn_frame, "Select", on_select, primary=True)
        select_btn.pack(side=LEFT, padx=5)
        
        cancel_btn = self.create_button(btn_frame, "Cancel", selector.destroy)
        cancel_btn.pack(side=LEFT, padx=5)
    
    def enter_url(self):
        if not self.service:
            messagebox.showwarning("Not Connected", "Please wait for authentication to complete.")
            return
        
        dialog = Toplevel(self.root)
        dialog.title("Enter Google Drive URL or ID")
        dialog.geometry("500x200")
        dialog.configure(bg=self.bg_color)
        dialog.transient(self.root)
        dialog.grab_set()
        
        Label(
            dialog,
            text="Enter Google Drive file URL or ID",
            font=("SF Pro Display", 14, "bold"),
            bg=self.bg_color,
            fg=self.text_color
        ).pack(pady=20)
        
        url_var = StringVar()
        entry = Entry(
            dialog,
            textvariable=url_var,
            font=("SF Pro Text", 12),
            relief=FLAT,
            bg=self.card_color
        )
        entry.pack(fill=X, padx=40, ipady=8)
        entry.focus()
        
        def on_submit():
            url = url_var.get().strip()
            if url:
                dialog.destroy()
                self.fetch_file_by_id(url)
        
        entry.bind('<Return>', lambda e: on_submit())
        
        btn_frame = Frame(dialog, bg=self.bg_color)
        btn_frame.pack(pady=20)
        
        submit_btn = self.create_button(btn_frame, "Fetch File", on_submit, primary=True)
        submit_btn.pack(side=LEFT, padx=5)
        
        cancel_btn = self.create_button(btn_frame, "Cancel", dialog.destroy)
        cancel_btn.pack(side=LEFT, padx=5)
    
    def fetch_file_by_id(self, id_or_url):
        def fetch():
            try:
                file_id = self.extract_file_id(id_or_url)
                if not file_id:
                    self.update_status("❌ Invalid URL or ID", error=True)
                    messagebox.showerror("Invalid Input", "Could not extract file ID from the provided URL or ID.")
                    return
                
                self.update_status("🔎 Fetching file details...")
                file_meta = self.service.files().get(
                    fileId=file_id,
                    fields="id, name, size, mimeType"
                ).execute()
                
                self.current_download = file_meta
                self.root.after(0, self.display_file_info)
                self.update_status("✅ File loaded")
            except Exception as e:
                self.update_status("❌ Failed to fetch file", error=True)
                messagebox.showerror("Error", f"Failed to fetch file: {str(e)}")
        
        threading.Thread(target=fetch, daemon=True).start()
    
    def extract_file_id(self, id_or_url):
        match = re.search(r"(?:/d/|id=)([-\w]{25,})", id_or_url)
        if match:
            return match.group(1)
        if " " not in id_or_url and "/" not in id_or_url:
            return id_or_url
        return None
    
    def display_file_info(self):
        if not self.current_download:
            return
        
        name = self.current_download.get('name', 'Unknown')
        size = int(self.current_download.get('size', 0))
        
        self.file_name_label.config(text=f"📄 {name}")
        self.file_size_label.config(text=f"Size: {self.format_size(size)}")
        
        self.info_frame.pack(fill=X, pady=(0, 20))
        self.download_btn.config(state=NORMAL)
    
    def browse_location(self):
        directory = filedialog.askdirectory(initialdir=self.location_var.get())
        if directory:
            self.location_var.set(directory)
    
    def start_download(self):
        if not self.current_download:
            return
        
        self.download_active = True
        self.stop_download_flag = False
        
        # Show stop button, hide download button
        self.download_btn.pack_forget()
        self.stop_btn.pack(fill=X)
        self.stop_btn.config(state=NORMAL)
        
        self.browse_btn.config(state=DISABLED)
        self.url_btn.config(state=DISABLED)
        
        save_dir = self.location_var.get()
        file_name = self.current_download['name']
        file_path = os.path.join(save_dir, file_name)
        
        # Add to download history
        file_id = self.current_download['id']
        file_size = int(self.current_download.get('size', 0))
        self.download_history.add_download(
            file_id, file_name, file_size, file_path, "downloading"
        )
        
        self.download_thread = threading.Thread(
            target=self.download_file,
            args=(self.current_download, file_path),
            daemon=True
        )
        self.download_thread.start()
    
    def stop_download(self):
        """Stop the current download"""
        self.stop_download_flag = True
        self.download_active = False
        self.update_status("⏸ Download stopped - progress saved")
    
    def download_file(self, file_meta, file_path):
        try:
            file_id = file_meta["id"]
            size = int(file_meta.get("size", 0))
            
            if size == 0:
                self.update_status("❌ Empty file", error=True)
                self.download_history.update_download(file_id, status="error")
                return
            
            start_byte = 0
            mode = "wb"
            
            if os.path.exists(file_path):
                start_byte = os.path.getsize(file_path)
                if start_byte == size:
                    self.update_status("✅ File already complete")
                    self.update_progress(100, "Download complete!")
                    self.download_history.update_download(file_id, status="completed", progress=100, downloaded_bytes=size)
                    self.enable_buttons_after_download()
                    self.load_download_history()
                    return
                mode = "ab"
                self.update_status(f"▶️ Resuming from {self.format_size(start_byte)}...")
            else:
                self.update_status("▶️ Starting download...")
            
            url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media"
            headers = {
                "Authorization": f"Bearer {self.service._http.credentials.token}",
                "Range": f"bytes={start_byte}-{size - 1}"
            }
            
            with requests.get(url, headers=headers, stream=True) as r:
                r.raise_for_status()
                with open(file_path, mode) as fh:
                    for chunk in r.iter_content(chunk_size=CHUNK_SIZE):
                        # Check if stop was requested
                        if self.stop_download_flag:
                            self.update_status("⏸ Download stopped - you can resume later")
                            downloaded = self.format_size(fh.tell())
                            total = self.format_size(size)
                            progress = (fh.tell() / size) * 100
                            
                            self.update_progress(progress, f"Paused at {downloaded} / {total}")
                            self.download_history.update_download(
                                file_id, 
                                status="paused", 
                                progress=progress, 
                                downloaded_bytes=fh.tell()
                            )
                            self.load_download_history()
                            return
                        
                        if chunk:
                            fh.write(chunk)
                            progress = (fh.tell() / size) * 100
                            self.update_progress(
                                progress,
                                f"Downloading... {self.format_size(fh.tell())} / {self.format_size(size)}"
                            )
                            
                            # Update database every 1MB to avoid too many writes
                            if fh.tell() % (1024 * 1024) < CHUNK_SIZE:
                                self.download_history.update_download(
                                    file_id, 
                                    status="downloading", 
                                    progress=progress, 
                                    downloaded_bytes=fh.tell()
                                )
            
            self.update_status(f"✅ Downloaded to {file_path}")
            self.update_progress(100, "Download complete!")
            self.download_history.update_download(
                file_id, 
                status="completed", 
                progress=100, 
                downloaded_bytes=size
            )
            self.load_download_history()
            messagebox.showinfo("Success", f"File downloaded successfully!\n\n{file_path}")
            
        except Exception as e:
            if not self.stop_download_flag:
                self.update_status(f"❌ Download failed: {str(e)}", error=True)
                self.download_history.update_download(file_id, status="error")
                self.load_download_history()
                messagebox.showerror("Download Error", f"Download failed: {str(e)}")
        finally:
            self.download_active = False
            self.enable_buttons_after_download()
    
    def enable_buttons_after_download(self):
        self.root.after(0, lambda: self.stop_btn.pack_forget())
        self.root.after(0, lambda: self.download_btn.pack(fill=X, pady=(0, 10)))
        self.root.after(0, lambda: self.download_btn.config(state=NORMAL))
        self.root.after(0, lambda: self.browse_btn.config(state=NORMAL))
        self.root.after(0, lambda: self.url_btn.config(state=NORMAL))
        
        # Update button text based on whether file is partially downloaded
        if self.current_download:
            save_dir = self.location_var.get()
            file_name = self.current_download['name']
            file_path = os.path.join(save_dir, file_name)
            
            if os.path.exists(file_path):
                size = int(self.current_download.get('size', 0))
                downloaded = os.path.getsize(file_path)
                if 0 < downloaded < size:
                    self.root.after(0, lambda: self.download_btn.config(text="▶️ Resume Download"))
                else:
                    self.root.after(0, lambda: self.download_btn.config(text="⬇ Start Download"))
            else:
                self.root.after(0, lambda: self.download_btn.config(text="⬇ Start Download"))
    
    def update_progress(self, percentage, text):
        self.root.after(0, lambda: self.progress_bar.config(value=percentage))
        self.root.after(0, lambda: self.progress_label.config(text=text))
        self.root.after(0, lambda: self.percentage_label.config(text=f"{percentage:.1f}%"))
    
    def update_status(self, message, error=False):
        color = self.error_color if error else self.secondary_text
        self.root.after(0, lambda: self.status_label.config(text=message, fg=color))
    
    def format_size(self, bytes_size):
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if bytes_size < 1024.0:
                return f"{bytes_size:.1f} {unit}"
            bytes_size /= 1024.0
        return f"{bytes_size:.1f} PB"

if __name__ == "__main__":
    root = Tk()
    app = GoogleDriveDownloaderGUI(root)
    root.mainloop()