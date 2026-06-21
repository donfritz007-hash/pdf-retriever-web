import io
import re
import socket
import time
import ipaddress
from dataclasses import dataclass
from typing import Dict, List, Tuple
from urllib.parse import urljoin, urlparse, unquote

import requests
import streamlit as st
from bs4 import BeautifulSoup
from pypdf import PdfReader, PdfWriter


APP_NAME = "PDF Retriever Web"
USER_AGENT = "PDF Retriever Web - public PDF merger"


@dataclass
class FoundPDF:
    url: str
    title: str
    filename: str
    size_bytes: int = 0
    status: str = "Found"


def clean_filename(text: str) -> str:
    text = unquote(text or "")
    text = text.replace(".pdf", "")
    text = re.sub(r"[^\w\-. ]+", "_", text)
    text = re.sub(r"\s+", "_", text.strip())
    text = text.strip("._")
    return (text[:130] or "document") + ".pdf"


def filename_from_url(url: str, title: str = "") -> str:
    name = unquote(urlparse(url).path.split("/")[-1])
    if not name or ".pdf" not in name.lower():
        name = clean_filename(title or "document")
    elif not name.lower().endswith(".pdf"):
        name = clean_filename(name)
    else:
        name = clean_filename(name[:-4])
    return name


def is_private_or_local_host(hostname: str) -> bool:
    if not hostname:
        return True

    lowered = hostname.lower().strip()
    blocked_names = {"localhost", "local", "ip6-localhost"}
    if lowered in blocked_names or lowered.endswith(".local"):
        return True

    try:
        # Direct IP in URL
        ip = ipaddress.ip_address(lowered)
        return (
            ip.is_private or ip.is_loopback or ip.is_link_local or
            ip.is_multicast or ip.is_reserved or ip.is_unspecified
        )
    except ValueError:
        pass

    try:
        # DNS can resolve to more than one IP; block if any resolved address is private/local.
        results = socket.getaddrinfo(hostname, None)
        for result in results:
            ip_text = result[4][0]
            ip = ipaddress.ip_address(ip_text)
            if (
                ip.is_private or ip.is_loopback or ip.is_link_local or
                ip.is_multicast or ip.is_reserved or ip.is_unspecified
            ):
                return True
    except Exception:
        # If we cannot resolve it, do not allow the cloud app to try it.
        return True

    return False


def validate_public_http_url(url: str) -> Tuple[bool, str]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, "Only http:// and https:// links are allowed."
    if not parsed.netloc:
        return False, "That does not look like a valid website URL."
    if is_private_or_local_host(parsed.hostname or ""):
        return False, "This host is private, local, blocked, or cannot be resolved from the server."
    return True, ""


def same_domain(base_url: str, test_url: str) -> bool:
    return urlparse(base_url).netloc.lower() == urlparse(test_url).netloc.lower()


def same_section(base_url: str, test_url: str) -> bool:
    base = urlparse(base_url)
    test = urlparse(test_url)
    if base.netloc.lower() != test.netloc.lower():
        return False
    base_path = base.path.rstrip("/")
    test_path = test.path.rstrip("/")
    if not base_path:
        return True
    return test_path.startswith(base_path)


def should_follow_link(base_url: str, link_url: str, scan_mode: str) -> bool:
    if scan_mode == "Current page only":
        return False
    if scan_mode == "Same section/folder":
        return same_section(base_url, link_url)
    if scan_mode == "Whole same domain":
        return same_domain(base_url, link_url)
    return False


def looks_like_pdf(url: str) -> bool:
    return ".pdf" in urlparse(url).path.lower()


def normalize_url(url: str) -> str:
    return url.split("#")[0].strip()


def fetch_page(url: str) -> str:
    ok, reason = validate_public_http_url(url)
    if not ok:
        raise RuntimeError(reason)
    response = requests.get(
        url,
        timeout=25,
        headers={"User-Agent": USER_AGENT},
    )
    response.raise_for_status()
    return response.text


def collect_pdf_links(
    start_url: str,
    scan_mode: str,
    max_pages: int,
    max_pdfs: int,
    allow_cross_domain_pdfs: bool,
    delay_seconds: float,
) -> Dict[str, FoundPDF]:
    queue = [start_url]
    visited = set()
    pdfs: Dict[str, FoundPDF] = {}

    while queue and len(visited) < max_pages and len(pdfs) < max_pdfs:
        page_url = normalize_url(queue.pop(0))
        if page_url in visited:
            continue

        visited.add(page_url)

        try:
            html = fetch_page(page_url)
        except Exception as exc:
            st.warning(f"Skipped page: {page_url} - {exc}")
            continue

        soup = BeautifulSoup(html, "html.parser")

        for a in soup.find_all("a", href=True):
            raw_href = a.get("href", "")
            full_url = normalize_url(urljoin(page_url, raw_href))
            title = a.get_text(" ", strip=True)

            if not full_url.startswith(("http://", "https://")):
                continue

            if looks_like_pdf(full_url):
                if not allow_cross_domain_pdfs and not same_domain(start_url, full_url):
                    continue
                if full_url not in pdfs:
                    pdfs[full_url] = FoundPDF(
                        url=full_url,
                        title=title,
                        filename=filename_from_url(full_url, title),
                    )
                if len(pdfs) >= max_pdfs:
                    break
            else:
                if should_follow_link(start_url, full_url, scan_mode):
                    if full_url not in visited and full_url not in queue:
                        queue.append(full_url)

        if delay_seconds > 0:
            time.sleep(delay_seconds)

    return pdfs


def download_pdf(url: str, max_single_mb: int) -> bytes:
    ok, reason = validate_public_http_url(url)
    if not ok:
        raise RuntimeError(reason)

    max_single_bytes = max_single_mb * 1024 * 1024
    chunks = []
    total = 0

    with requests.get(
        url,
        timeout=60,
        stream=True,
        headers={"User-Agent": USER_AGENT},
    ) as response:
        response.raise_for_status()

        for chunk in response.iter_content(chunk_size=1024 * 256):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_single_bytes:
                raise RuntimeError(f"PDF is over the single-file limit of {max_single_mb} MB.")
            chunks.append(chunk)

    data = b"".join(chunks)

    # Basic check so we do not merge an HTML error page renamed as .pdf.
    try:
        PdfReader(io.BytesIO(data))
    except Exception as exc:
        raise RuntimeError(f"Downloaded file is not a readable PDF: {exc}")

    return data


def unique_name(name: str, used: set) -> str:
    original = name
    stem = name[:-4] if name.lower().endswith(".pdf") else name
    counter = 2
    while name in used:
        name = f"{stem}_{counter}.pdf"
        counter += 1
    used.add(name)
    return name


def merge_pdf_bytes(items: List[Tuple[str, bytes]]) -> bytes:
    writer = PdfWriter()

    for filename, data in items:
        reader = PdfReader(io.BytesIO(data))
        start_page = len(writer.pages)

        for page in reader.pages:
            writer.add_page(page)

        try:
            writer.add_outline_item(filename, start_page)
        except Exception:
            pass

    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def human_mb(byte_count: int) -> str:
    return f"{byte_count / (1024 * 1024):.1f} MB"


st.set_page_config(
    page_title=APP_NAME,
    page_icon="📄",
    layout="wide",
)

st.title("📄 PDF Retriever Web")
st.caption("Paste a public documents page, scan for PDFs, merge them, and download one combined PDF.")

with st.expander("What this does", expanded=False):
    st.write(
        """
        This web version is made for public PDF pages such as meeting minutes, agendas,
        reports, forms, and public document archives. It does not need a login.

        It temporarily downloads PDFs, merges them into one bookmarked file, and gives
        the user a download button for the final merged PDF.
        """
    )

url = st.text_input(
    "Public website URL to scan",
    value="https://eastdeertownship.org/meeting-minutes/",
    placeholder="https://example.gov/meeting-minutes/",
)

col1, col2, col3 = st.columns(3)

with col1:
    scan_mode = st.selectbox(
        "Scan range",
        ["Current page only", "Same section/folder", "Whole same domain"],
        index=0,
    )
    max_pages = st.number_input("Max pages to scan", min_value=1, max_value=300, value=25, step=1)

with col2:
    max_pdfs = st.number_input("Max PDFs to merge", min_value=1, max_value=250, value=75, step=1)
    max_single_mb = st.number_input("Max size per PDF (MB)", min_value=1, max_value=100, value=25, step=1)

with col3:
    max_total_mb = st.number_input("Max total PDF download size (MB)", min_value=5, max_value=500, value=150, step=5)
    allow_cross_domain_pdfs = st.checkbox("Allow PDF files from other domains", value=False)

delay_seconds = 0.2

run = st.button("Scan, merge, and prepare download", type="primary")

if run:
    ok, reason = validate_public_http_url(url)
    if not ok:
        st.error(reason)
        st.stop()

    status = st.empty()
    progress = st.progress(0)

    status.info("Scanning page(s) for PDF links...")
    pdfs = collect_pdf_links(
        start_url=url,
        scan_mode=scan_mode,
        max_pages=int(max_pages),
        max_pdfs=int(max_pdfs),
        allow_cross_domain_pdfs=allow_cross_domain_pdfs,
        delay_seconds=delay_seconds,
    )

    if not pdfs:
        st.warning("No PDF links were found.")
        st.stop()

    st.success(f"Found {len(pdfs)} PDF link(s). Downloading and checking PDFs...")

    downloaded: List[Tuple[str, bytes]] = []
    report = []
    used_names = set()
    total_bytes = 0
    max_total_bytes = int(max_total_mb) * 1024 * 1024

    for i, pdf in enumerate(pdfs.values(), start=1):
        progress.progress(min(i / max(len(pdfs), 1), 1.0))
        status.info(f"Downloading {i} of {len(pdfs)}: {pdf.filename}")

        try:
            data = download_pdf(pdf.url, int(max_single_mb))
            total_bytes += len(data)

            if total_bytes > max_total_bytes:
                report.append({
                    "File": pdf.filename,
                    "URL": pdf.url,
                    "Status": f"Skipped - total limit over {max_total_mb} MB",
                    "Size": human_mb(len(data)),
                })
                total_bytes -= len(data)
                continue

            final_name = unique_name(pdf.filename, used_names)
            downloaded.append((final_name, data))
            report.append({
                "File": final_name,
                "URL": pdf.url,
                "Status": "Merged",
                "Size": human_mb(len(data)),
            })

        except Exception as exc:
            report.append({
                "File": pdf.filename,
                "URL": pdf.url,
                "Status": f"Failed - {exc}",
                "Size": "",
            })

    if not downloaded:
        st.error("No readable PDFs were downloaded, so there is nothing to merge.")
        st.dataframe(report, use_container_width=True)
        st.stop()

    status.info("Merging PDFs...")
    merged = merge_pdf_bytes(downloaded)
    progress.progress(1.0)
    status.success("Merged PDF is ready.")

    safe_site = clean_filename(urlparse(url).netloc.replace(".", "_"))[:-4]
    out_name = f"PDF_Retriever_Merged_{safe_site}.pdf"

    st.subheader("Download")
    st.write(f"Merged **{len(downloaded)} PDF(s)** into one file. Total downloaded size: **{human_mb(total_bytes)}**.")

    st.download_button(
        label="Download Final Merged PDF",
        data=merged,
        file_name=out_name,
        mime="application/pdf",
        type="primary",
    )

    st.subheader("Scan report")
    st.dataframe(report, use_container_width=True)

    report_text = "\n".join(
        f"{row['Status']} | {row['File']} | {row['Size']} | {row['URL']}"
        for row in report
    )
    st.download_button(
        label="Download scan report",
        data=report_text.encode("utf-8"),
        file_name="PDF_Retriever_Scan_Report.txt",
        mime="text/plain",
    )

st.divider()
st.caption(
    "Safety limits are built in because free hosting is not meant for unlimited scraping or huge PDF jobs. "
    "For very large archives, use the desktop/Pi version."
)
