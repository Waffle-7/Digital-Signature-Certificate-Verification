# Digital Signature-Based Certificate Verification System

An end-to-end cryptographic platform for issuing tamper-evident academic certificates and verifying their authenticity **offline** without relying on a centralized verification database. Developed as part of the *Advanced Cryptography (SEC3104)* course at the **Department of Cybersecurity, Umm Al-Qura University** (2026), the system prevents both data alteration and visual layout forgery by cryptographically binding textual and visual document fingerprints.

---

### 🔐 Two-Layer Cryptographic Protocol

#### 1. Issuance & Signing Phase (University Authority)
1. **Textual Integrity (`SHA-256`):** Extracts graduate record details and computes a cryptographic hash ($T\_Hash$).
2. **Visual Layout Fingerprinting (`pHash`):** Uses **OpenCV** and **ImageHash** to generate a perceptual hash ($V\_Hash$) capturing document geometry, logos, and spacing to detect layout attacks.
3. **Cryptographic Binding (`AES-256-GCM`):** Encrypts $T\_Hash$ using a key derived from $V\_Hash$, binding the student's data permanently to the physical visual layout of that specific certificate.
4. **Digital Signature (`RSA`):** Signs the encrypted payload using the issuing authority's private key to guarantee authenticity and non-repudiation.
5. **QR Code Embedding:** Encodes the signed payload into a tamper-evident QR code attached to the issued certificate.

#### 2. Offline Verification Phase (Employer / Verifier)
1. **QR Extraction & Signature Validation:** Scans the certificate's QR code and verifies the RSA signature using the university's pre-distributed public key.
2. **Visual & Textual Decryption Check:** Recomputes $V\_Hash'$ from the scanned certificate layout to decrypt the payload, then compares the extracted textual data against $T\_Hash$ via OCR and local SHA-256 hashing—requiring zero database queries.

---

### 🧰 Tech Stack
- **Backend & Cryptography:** Python 3, PyCryptodome (`RSA`, `AES-GCM`, `SHA-256`), OpenCV, Pillow, ImageHash, NumPy, `qrcode`, `pyzbar`, Tesseract OCR (`tessdata`)
- **Frontend:** React, Vite, Tailwind CSS

---

### 📁 Repository Structure
```text
├── backend/                  # Cryptographic core, OCR processing, and verification APIs
│   ├── app/                  # Main application logic and signing/verification modules
│   ├── scripts/              # Helper utilities and key/certificate processing scripts
│   ├── tessdata/             # Tesseract OCR language data models
│   └── requirements.txt      # Python backend dependencies
├── frontend/                 # Interactive issuance and employer verification web interface
│   ├── src/                  # React components and simulation workflows
│   ├── index.html            # Entry point
│   ├── package.json          # Frontend dependencies
│   └── vite.config.js        # Vite configuration
├── Project_Proposal.pdf      # System architecture, requirements, and sequence diagrams
└── IEEE_Research_Paper.pdf   # Formal IEEE technical paper and security evaluation
