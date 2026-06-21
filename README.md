# PDF Retriever Web

A simple Streamlit web app that scans a public webpage for PDF links, downloads readable PDFs temporarily, merges them into one bookmarked PDF, and gives the user a button to download the final merged PDF.

## What users do

1. Paste a public document page URL.
2. Click **Scan, merge, and prepare download**.
3. Download the final merged PDF.

## What the app does not do

- It does not store the PDFs permanently.
- It does not email anything.
- It does not need a login.
- It does not run the private Raspberry Pi watcher.

## Free hosting recommendation

Use **Streamlit Community Cloud**.

## Deploy steps

1. Create a free GitHub account if needed.
2. Create a new GitHub repository, for example: `pdf-retriever-web`.
3. Upload these files:
   - `app.py`
   - `requirements.txt`
   - `runtime.txt`
4. Go to Streamlit Community Cloud.
5. Create a new app.
6. Pick the GitHub repository.
7. Main file path: `app.py`
8. Deploy.

## Notes

Free hosting has limits. The app includes max PDF count, max page count, max single PDF size, and max total download size. For huge public archives, use the desktop or Raspberry Pi version instead.
