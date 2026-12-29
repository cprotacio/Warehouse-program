import time
import winsound
import tkinter as tk
from delivery_tab import parse_pentana_paste, add_order_record

def get_clipboard_text():
    try:
        r = tk.Tk()
        r.withdraw()
        text = r.clipboard_get()
        r.destroy()
        return text
    except Exception:
        return ""

def run_middleware():
    print("====================================================")
    print("  PENTANA -> SCANNER CLIPBOARD MIDDLEWARE ACTIVE")
    print("  1. Press 'S' on a part in Pentana")
    print("  2. Highlight & Right-Click in Pentana to copy")
    print("  3. Listen for the chime -> Orders auto-saved!")
    print("====================================================")

    last_clip = get_clipboard_text()

    while True:
        time.sleep(0.5)
        current_clip = get_clipboard_text()

        if current_clip and current_clip != last_clip:
            last_clip = current_clip
            up_clip = current_clip.upper()

            if "PART INFO" in up_clip and ("QPS" in up_clip or "ROJ" in up_clip or "J" in up_clip):
                extracted = parse_pentana_paste(current_clip)

                if extracted:
                    for item in extracted:
                        part_val = item["Part#"] or "UNKNOWN-PART"
                        note_val = item["Customer"] or "Auto from Pentana S"
                        add_order_record(
                            item["Order#"],
                            item["Make"],
                            part_val,
                            item["Qty"],
                            "PENDING DELIVERY",
                            note_val,
                            qty_req=item["Qty"],
                        )
                        print(f"[CAPTURED] {item['Order#']} | Part: {part_val} | Qty: {item['Qty']} | {note_val}")

                    winsound.Beep(880, 120)
                    winsound.Beep(1175, 160)

if __name__ == "__main__":
    run_middleware()
