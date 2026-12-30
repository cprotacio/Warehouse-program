def _read_camera_label(uploaded_img, mode="bin"):
    """Downscales phone photos to prevent OOM crashes, then reads barcode or EasyOCR text."""
    if uploaded_img is None:
        return "", ""

    try:
        img = ImageOps.exif_transpose(Image.open(uploaded_img)).convert("RGB")
        # Downscale huge phone camera photos (e.g. 4000px -> 1000px) so Streamlit Cloud never runs out of RAM
        img.thumbnail((1000, 1000))
        img_np = np.array(img)

        # 1A. Fast barcode check via pyzbar (if installed)
        if _pyzbar_decode is not None:
            barcodes = _pyzbar_decode(img)
            if barcodes:
                return barcodes[0].data.decode("utf-8").strip().upper(), "Barcode"

        # 1B. Built-in OpenCV barcode check
        if cv2 is not None and hasattr(cv2, "barcode_BarcodeDetector"):
            detector = cv2.barcode_BarcodeDetector()
            ok, decoded_info, _, _ = detector.detectAndDecode(img_np)
            if ok and decoded_info:
                for code in decoded_info:
                    if code.strip():
                        return code.strip().upper(), "Barcode"

        # 2. EasyOCR fallback for plain-text shelf/part labels
        reader = _get_ocr_reader()
        if reader is None:
            return "", ""

        results = reader.readtext(img_np, detail=0)
        if not results:
            return "", ""

        cleaned = [re.sub(r"[^A-Z0-9\-/ ]", "", r.upper()).strip() for r in results]
        cleaned = [c for c in cleaned if len(c) >= 2]
        if not cleaned:
            return "", ""

        if mode == "bin":
            bin_candidates = [c for c in cleaned if any(ch.isdigit() for ch in c)]
            best = bin_candidates[0] if bin_candidates else cleaned[0]
            return best, "OCR Text"

        best = max(cleaned, key=len)
        return best, "OCR Text"
    except Exception as e:
        st.warning(f"Photo scan skipped ({e}) — type the code manually below.")
        return "", ""
