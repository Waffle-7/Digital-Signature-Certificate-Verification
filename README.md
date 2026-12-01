# Digital Signature-Based Certificate Verification System

An end-to-end cryptographic platform for issuing tamper-evident academic certificates and verifying their authenticity **offline** without relying on a centralized verification database. Developed as part of the *Advanced Cryptography (SEC3104)* course at the **Department of Cybersecurity, Umm Al-Qura University** (2026), the system prevents both textual alteration and visual layout forgery by cryptographically binding document content and visual structure.

---

### 🔐 Two-Layer Cryptographic Protocol

#### 1. Issuance & Signing Phase (University Authority)
1. **Textual Integrity (`SHA-256`):** Normalizes graduate fields and computes a deterministic cryptographic hash ($T\_Hash$).
2. **Visual Layout Fingerprinting (`pHash`):** Uses **PyMuPDF**, **Pillow**, and **ImageHash** (with QR-region masking) to compute a perceptual hash ($V\_Hash$) capturing document geometry, logos, and layout spacing.
3. **Authenticated Cryptographic Binding (`AES-256-GCM`):** Encrypts the combined payload (`T_Data || T_Hash || V_Hash`) using a fresh 256-bit symmetric key and 96-bit nonce per issuance.
4. **Digital Signature (`RSA-PSS 2048-bit`):** Signs the concatenated cryptographic envelope (`Nonce || Ciphertext || K_aes`) using the university's private key to guarantee authenticity and non-repudiation.
5. **QR Code Embedding:** Encodes the signed cryptographic envelope into a tamper-evident QR code embedded into the issued PDF certificate.

#### 2. Offline Verification Phase (Employer / Verifier)
1. **Signature Validation:** Extracts the embedded proof and verifies the **RSA-PSS** signature using the university's pre-distributed public PEM key.
2. **Decryption & Dual Integrity Check:** Decrypts the envelope via **AES-GCM**, recomputes $V\_Hash'$ from the certificate layout and $T\_Hash'$ from extracted text (`PyMuPDF` / `pytesseract`), and verifies exact matches—requiring zero database queries.

---

### 🧰 Tech Stack
- **Backend & Cryptography:** Python 3.13, FastAPI, Uvicorn, `cryptography` (`RSA-PSS`, `AESGCM`, `SHA-256`), PyMuPDF, Pillow, ImageHash, `qrcode`, Tesseract OCR (`pytesseract`)
- **Frontend:** React, Vite, Tailwind CSS

---

### 📁 Repository Structure
```text
├── backend/                                        # FastAPI cryptographic engine, OCR, and verification APIs
│   ├── app/                                        # Core signing, verification, and PDF processing modules
│   ├── scripts/                                    # Key generation and helper utilities
│   ├── tessdata/                                   # Tesseract OCR language data models
│   └── requirements.txt                            # Python backend dependencies
├── frontend/                                       # Interactive University Issuer & Employer Verifier UI
│   ├── src/                                        # React components and verification workflows
│   ├── index.html                                  # Entry point
│   ├── package.json                                # Frontend dependencies
│   └── vite.config.js                              # Vite configuration
├── Digital-Signature-Certificate-Verification.pdf  # Formal IEEE research paper and security evaluation
└── Project_Proposal.pdf                            # System architecture, requirements, and sequence diagrams
