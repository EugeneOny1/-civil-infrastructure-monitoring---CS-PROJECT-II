# InfraVision — Comprehensive Technical & Defense Walkthrough

**Project:** Computer Vision-Based Civil Infrastructure Monitoring System (**InfraVision**)  
**Author:** Eugene Onyango Odhiambo (166333, ICS 4B), Strathmore University  
**Supervisor:** Dr. Deperias Kerre  
**Primary Existing Documentation Preserved:** `README.md`, `docs/README.md`, `INFRAVISION_POST_DEPLOYMENT_REFINEMENT_REPORT.md`, `INFRAVISION_FULL_SYSTEM_VERIFICATION_REPORT.md`, `INFRAVISION_FINAL_AUTHENTICATION_AND_NOTIFICATIONS_REPORT.md`

---

## A. Overall System Architecture

InfraVision is a **single-service, full-stack web application** that integrates a responsive Single-Page Application (SPA) frontend, a modular Flask REST API backend, a live TensorFlow **SSD-MobileNetV2 V2.1** object-detection SavedModel, MongoDB Atlas persistence, Azure Blob Storage for defect photography, Azure Communication Services (ACS) Email for 2FA OTP and collaboration invitations, and Leaflet + OpenStreetMap for geographic monitoring.

```text
+-------------------------------------------------------------------------+
|                    CLIENT BROWSER (Desktop / Mobile)                    |
|  frontend/index.html + main.css + components.css                        |
|  JS Modules: api.js | app.js | submission.js | dashboard.js |           |
|              review.js | map.js                                         |
+------------------------------------+------------------------------------+
                                     | Same-origin HTTPS (/api/* & static)
                                     v
+-------------------------------------------------------------------------+
|        PRODUCTION CONTAINER (Dockerfile -> Gunicorn -> wsgi:app)        |
|  --workers 1 --threads 4 --timeout 300 (PORT 8080)                      |
|  +-------------------------------------------------------------------+  |
|  | Flask App Factory: backend/app/__init__.py (create_app)           |  |
|  | Blueprints: auth | users | reports | assets | reviews |           |  |
|  |             analytics | admin                                     |  |
|  +----+-----------------------+-----------------------+--------------+  |
|       |                       |                       |                 |
|       v                       v                       v                 |
|  InferenceService        SeverityService      MonitoringIntelligence    |
|  (inference.py)          (severity.py)        (monitoring_intelligence) |
|  V2.1 SavedModel         RVSI (0-100) +       Rule-based intent +       |
|  Global thresh: 0.30     FHWA LTPP depth &    MongoDB + Open-Meteo +    |
|  Class-aware NMS: 0.50   crack width rules    KeNHA/KURA/KMD/NCA KB     |
+-------+-----------------------+-----------------------+-----------------+
        |                       |                       |
        v                       v                       v
  MongoDB Atlas          Azure Blob Storage      ACS Email (HTTPS)
  (civil_infrastructure) (defect-images)         (OTP & Invitations)
```

### Key Architectural Decisions
- **Why single-service (Flask serves both static frontend and `/api/*`)?** Eliminates cross-origin cookie/CORS complexity in production (`ProductionConfig.CORS_ORIGINS = []` enforces same-origin), simplifies CI/CD into one immutable Docker image, and keeps cold-start overhead bounded.
- **Why `--workers 1 --threads 4` in Gunicorn (`Dockerfile:54`)?** Loading the TensorFlow V2.1 SavedModel once per process prevents duplicating ~500–800 MB of TensorFlow graph memory across multiple workers while still handling concurrent I/O requests via threads.

---

## B. Python Fundamentals Through InfraVision

InfraVision applies core Python constructs cleanly across a layered MVC/Service architecture:

1. **Functions & Return Values (`backend/app/services/inference.py:231-263`)**: `calculate_box_iou(box_a, box_b) -> float` takes two bounding boxes (either normalized `[ymin, xmin, ymax, xmax]` lists or pixel dicts), computes intersection width/height with `max(0.0, ...)`, guards against division by zero (`if union_area <= 0.0: return 0.0`), and returns a `float`.
2. **Classes & OOP (`backend/app/models/user.py:4-120`)**: `User` encapsulates attributes (`name`, `email`, `role`, `verification_status`, `password_hash`), methods (`check_password`, `to_dict`), a `@classmethod` constructor (`from_dict`), and inheritance (`class Administrator(User)`).
3. **Imports & Modular Services (`backend/app/services/`)**: Each domain concern is isolated in its own module (`inference.py`, `severity.py`, `validation.py`, `database.py`, `email_service.py`, `notification_service.py`, `storage.py`, `monitoring_intelligence.py`, `weather_service.py`, `corridor_knowledge_service.py`) and exported as a singleton instance.
4. **Dictionaries, Lists & Comprehensions (`backend/app/routes/analytics.py:86-117`)**: Reports returned from MongoDB are Python `list`s of `dict`s filtered with list comprehensions and generator expressions (`sum(1 for r in all_reports if ...)`).
5. **Decorators (`backend/app/utils/auth_helpers.py:151-192`)**: `@login_required` and `@role_required('engineer', 'admin')` use `functools.wraps` to intercept every protected route, validate the `Authorization: Bearer <JWT>` header, fetch the live user document by `_id`, verify role and Engineer accreditation (`verification_status == 'verified'`), and inject `current_user` into the route function.
6. **Exception Handling (`backend/app/services/database.py:85-123`)**: `DatabaseService.connect()` wraps `MongoClient` connection in `try/except`: in production (`REQUIRE_PERSISTENT_DB=True`), failures raise `RuntimeError` loudly (fail-fast); in local development/testing, it gracefully falls back to an isolated in-memory mock store.
7. **Type Hints (`backend/app/services/severity.py:207-215`)**: Uses `typing` annotations (`List`, `Dict`, `Any`, `Optional`, `Union`, `Tuple`) for clarity and static verification.
8. **File & Image Processing (`backend/app/services/inference.py:171-211`)**: `preprocess_image()` validates image integrity via Pillow (`Image.open(...).verify()`), converts to 3-channel RGB (`img.convert('RGB')`), and casts to a `uint8` NumPy array without distorting original aspect ratios.

---

## C. SSD-MobileNetV2 and Model Training

- **Architecture:** Single Shot MultiBox Detector (**SSD**) with a **MobileNetV2** backbone and **FPNLite** (Feature Pyramid Network Lite) feature extractor, trained via the TensorFlow Object Detection API (notebooks `01` through `07` in `notebooks/`).
- **Why SSD-MobileNetV2?** Single-stage detection predicts class scores and bounding-box offsets in one forward pass, offering low CPU latency suitable for containerized cloud deployment without requiring expensive GPUs. MobileNetV2's depthwise separable convolutions keep the model compact (~20 MB SavedModel).
- **Transfer Learning:** Initialized from COCO-pretrained weights and fine-tuned on annotated civil infrastructure road/pavement defect images across three target classes (`configs/label_map.pbtxt`):
  - **Class 1:** `Crack`
  - **Class 2:** `Pothole`
  - **Class 3:** `Surface deterioration`
- **Verified Production Artifact (`ssd_mobilenet_v2_lr00015_step1500_v2_1`):**
  - Exported as a TensorFlow SavedModel in `backend/models/structural_defect_detector/` with `serving_default` signature accepting `uint8` RGB tensor `[1, H, W, 3]`.
  - Integrity is enforced in CI (`.github/workflows/deploy-azure.yml:110-117`) and automated tests (`tests/test_azure_deployment_readiness.py:test_07`) via exact SHA-256 verification (`saved_model.pb`: `384977d303af3e293dfbff4ae922cd0e7fd8a72b9a9713bb08b9378fc2f205a9`).
- **Training vs. Validation vs. Held-Out Testing:** Training updates weights; validation tunes hyperparameters (learning rate `0.0015`, step `1500`); held-out testing measures unbiased generalization on unseen images. Class imbalance (more cracks/potholes than surface deterioration in field datasets) is an important limitation documented in evaluation.

---

## D. Non-Maximum Suppression (NMS) — Deep Dive

### Why Overlapping Boxes Occur
SSD evaluates thousands of default anchor boxes across multiple spatial feature maps. A single pothole or crack frequently activates several neighboring anchors simultaneously, generating multiple overlapping candidate boxes for the same physical defect.

### Intersection over Union (IoU)
For two boxes $A$ and $B$:
$$\text{IoU}(A, B) = \frac{\text{Area}(A \cap B)}{\text{Area}(A \cup B)} = \frac{\text{Area}(A \cap B)}{\text{Area}(A) + \text{Area}(B) - \text{Area}(A \cap B)}$$

### Exact InfraVision Implementation (`backend/app/services/inference.py`)
1. **Confidence Thresholding FIRST (Global `0.30`, lines 444–448):** Discard every raw prediction with `score < 0.30`. This controls *sensitivity vs. noise* independently of box overlap.
2. **Class-Aware Hard NMS SECOND (IoU `0.50`, lines 266–296, invoked at line 505):**
   - Sort surviving detections descending by `confidence`.
   - Keep the highest-scoring box; suppress any lower-scoring box **of the SAME `class_id`** whose `IoU >= 0.50`.
   - **Critical domain design:** Overlapping boxes of **different classes** (e.g., a `Crack` radiating around a `Pothole`) are **preserved** (never suppressed across classes) and flagged in `cross_class_overlaps` for Engineer review.

### Worked Numerical Example
Suppose three predictions survive the `0.30` confidence threshold:
- Box 1: `Pothole`, score `0.85`, normalized `[0.10, 0.10, 0.50, 0.50]` (area = `0.40 × 0.40 = 0.16`)
- Box 2: `Pothole`, score `0.62`, normalized `[0.12, 0.12, 0.48, 0.48]` (area = `0.36 × 0.36 = 0.1296`)
- Box 3: `Crack`, score `0.58`, normalized `[0.10, 0.10, 0.50, 0.50]` (area = `0.16`)

1. Box 1 (`Pothole`, `0.85`) is accepted first.
2. Box 2 (`Pothole`, `0.62`) is same class (`class_id == 2`): Intersection = `0.1296`, Union = `0.16 + 0.1296 - 0.1296 = 0.16`, so $\text{IoU} = 0.1296 / 0.16 = 0.81 \ge 0.50$ → **Suppressed**.
3. Box 3 (`Crack`, `0.58`) has `IoU = 1.0` with Box 1, **but** `class_id == 1 != 2` → **Preserved** as co-located multi-class evidence!

### NMS IoU vs. Evaluation Matching IoU (mAP)
- **NMS IoU (`0.50`)** is a *runtime post-processing parameter* comparing two **predicted** boxes of the same class to eliminate duplicates.
- **Evaluation IoU (`0.50` in mAP@0.50)** is an *offline measurement criterion* comparing a **predicted** box against a **ground-truth** annotated box to classify it as a True Positive or False Positive.

---

## E. Relative Visual Severity Index (RVSI)

Implemented in `backend/app/services/severity.py` (`SeverityService.calculate_rvsi`, lines 207–301):

$$\text{RVSI} = \text{clamp}_{[0, 100]}\Big(100 \times \big(0.50 \sqrt{\text{area\_extent}} + 0.35 \times \text{spatial\_span} + 0.15 \times \text{multiplicity}\big)\Big)$$

- **`area_extent`** (`calculate_boxes_union_area`, lines 150–204): Exact 2D sweep-line geometric union of all cleaned normalized bounding boxes divided by image area (in `[0, 1]`). Prevents double-counting overlapping boxes. Square root ($\sqrt{\cdot}$) gives meaningful visual sensitivity to moderate defects without saturating too early.
- **`spatial_span`** (lines 253–269): Maximum normalized bounding-box diagonal across detections: $\max_i \frac{\sqrt{w_i^2 + h_i^2}}{\sqrt{2}} \in [0, 1]$.
- **`multiplicity`** (lines 272–273): $\min(\text{detection\_count} / 5.0, 1.0) \in [0, 1]$.
- **Model confidence is intentionally NOT a component of RVSI**—confidence reflects detector certainty, not physical distress severity.
- **Severity Categories:**
  - `Low`: $\text{RVSI} < 20.0$
  - `Moderate`: $20.0 \le \text{RVSI} < 45.0$
  - `Critical`: $\text{RVSI} \ge 45.0$
- **Multi-Image Aggregation (`calculate_report_rvsi`, lines 318–356):**
  - Single image: $\text{report\_rvsi} = \text{image\_rvsi}$
  - Multiple images ($\ge 2$): $\text{report\_rvsi} = 0.70 \max(s_i) + 0.30 \operatorname{mean}(s_i)$
- **Important Engineering Disclaimer:** RVSI is strictly an **image-derived visual screening score** for triage prioritization—not a structural failure probability or physical depth/width certification.

---

## F. FHWA-Based Physical Measurement, Professional Assessment & Report Synchronization

### 1. Exact Implemented Engineering Standards (`backend/app/services/severity.py:362-463`, `backend/app/routes/reviews.py:1011-1129`)
InfraVision enforces strict separation between monocular image screening (RVSI) and physical field inspection (never inferring depth or crack width from a 2D photograph).

- **Unit Normalization (`normalize_measurement`, `severity.py:363-389`):** Converts `mm`, `cm` ($\times 10$), `m` ($\times 1000$), and `in` ($\times 25.4$) to millimeters (`mm`), rejecting negative or non-numeric values.
- **Pothole Physical Severity (`assess_pothole_fhwa`, `severity.py:392-420`):** Directly implements the **FHWA Long-Term Pavement Performance (LTPP) Distress Identification Manual** maximum pothole depth thresholds:
  - Depth $< 25\text{ mm}$ ($< 1.0\text{ in}$) → **`Low`**
  - $25\text{ mm} \le \text{Depth} \le 50\text{ mm}$ ($1.0\text{–}2.0\text{ in}$) → **`Moderate`**
  - Depth $> 50\text{ mm}$ ($> 2.0\text{ in}$) → **`High`**
  - *Worked Example:* Engineer enters `max_depth = 5.5`, `unit = 'cm'` → normalized to `55.0 mm` → `55.0 > 50.0` → **`High`** (`standard: 'FHWA_LTPP'`).
- **Crack Physical Severity (`assess_crack_fhwa`, `severity.py:423-462`):** Directly implements the **FHWA LTPP Distress Identification Manual (5th Rev.)** mean crack width rules **strictly for Longitudinal, Transverse, and Block pavement cracks**:
  - Mean width $\le 6\text{ mm}$ → **`Low`**
  - $6\text{ mm} < \text{Mean width} \le 19\text{ mm}$ → **`Moderate`**
  - Mean width $> 19\text{ mm}$ → **`High`**
  - For Fatigue/Alligator or Building/Structural cracks, `assess_crack_fhwa` intentionally returns `None` rather than misapplying pavement width-only rules.
  - *Worked Example:* Engineer enters `crack_type = 'Transverse'`, `crack_width = 12`, `unit = 'mm'` → `6.0 < 12.0 <= 19.0` → **`Moderate`** (`standard: 'FHWA_LTPP'`).
- **Surface Deterioration (`process_field_measurements`, `reviews.py:1085-1112`):** Records distress subtype (e.g., Raveling / Weathering), measured area ($\text{m}^2$), length, width, and method. Because no single FHWA numeric width/depth formula governs generic surface deterioration, `fhwa_assessment` is explicitly `None`—the Engineer assigns severity through professional judgment.

### 2. Preservation of Preliminary vs. Professional Data & Synchronization
When an Engineer submits measurements via `POST /api/reviews/report/<report_id>/measurements` or `POST /api/reviews/report/<report_id>/inspection-notebook`:
- **Original AI fields are NEVER overwritten:** `ai_assessments` retains the original V2.1 `defect_class`, `confidence_score`, `bounding_box`, and `rvsi_score`.
- **Append-only measurement history:** `metadata.physical_measurement_history` appends every measurement record with `engineer_id`, `engineer_name`, `registration_number`, and `timestamp`, while `metadata.physical_engineering_assessment` stores the latest FHWA assessment.
- **Cross-View Synchronization:** Defect Review, Inspection Notebook, Monitoring Dashboard (`dashboard.js:1612`), and the public-safe Infrastructure Map popup (`reports.py:1045-1085`, `map.js:554-595`) all read from the persisted MongoDB document. The map popup explicitly separates **AI Preliminary Assessment** (class, confidence, RVSI) from **Professional Engineering Assessment** (verified/corrected class, FHWA measured severity or `"Awaiting professional measurement"`, and verification/closure status) without exposing private Engineer notes or Citizen PII.
- **Why RVSI and FHWA Severity Cannot Be Subtracted:** RVSI is a dimensionless 0–100 2D image-geometry index; FHWA severity is a 3-tier physical distress rating derived from millimeter depth/width. Future research can evaluate rank correlation (e.g., Spearman's $\rho$ between RVSI and FHWA tier) and confusion matrices between AI classes and Engineer-verified classes—without treating `RVSI - FHWA` as an arithmetic error metric.

---

## G. Monitoring Intelligence Architecture, Data Provenance & RAG Assessment

### 1. Pipeline & Data Sources (`backend/app/services/monitoring_intelligence.py`, `backend/app/routes/analytics.py`)
```text
Engineer Query / Filter (County, Ward, Time Range, Mode)
   |
   v
GET /api/analytics/intelligence (analytics.py)
   |
   v
MonitoringIntelligenceService (monitoring_intelligence.py)
   +-- 1. Prompt-Injection Guard (regex INJECTION_PATTERNS)
   +-- 2. Rule-Based Weighted Keyword Intent Classifier (5 approved modes)
   +-- 3. Structured Slot Extractor (47 Kenya Counties, Roads, Defect Classes)
   +-- 4. Empirical Data Retrieval:
   |      * MongoDB `infrastructure_reports` (live records, status, RVSI, coords, dates)
   |      * Open-Meteo Historical Weather API via `weather_service.py` (cached in `weather_cache`)
   |      * Curated Engineering Knowledge Base (`corridor_knowledge_service.py`: KeNHA/KURA/KMD/NCA)
   +-- 5. Deterministic Statistical Aggregation (5 approved analytics functions)
   +-- 6. Evidence Threshold Check (returns honest "Not enough data" when sample is insufficient)
   +-- 7. Non-Causal Template Synthesis ("Observed association", never "Rain caused defect")
```

### 2. Is Monitoring Intelligence RAG? (Accurate Defense Answer)
**No — it is NOT Generative RAG.** Inspecting `monitoring_intelligence.py` confirms:
- There is **NO** LLM / generative language model, **NO** vector database, **NO** embeddings, and **NO** neural text generation.
- The source code itself explicitly declares at line 18 & 86:
  > `RAG_STATUS_NOTICE = "Retrieval-grounded intelligence implemented. Generative RAG not falsely claimed."`
- **Accurate Technical Classification for Defense:** **Hybrid Rule-Based Decision-Support & Retrieval-Grounded Analytics Engine** (combining deterministic MongoDB aggregations, external Open-Meteo precipitation retrieval, curated KeNHA/KURA/KMD/NCA engineering context, and weighted keyword intent routing).
- **Limitations & Biases to Acknowledge Honestly:** Unverified AI detections enter descriptive counts until reviewed; citizen reporting frequency varies by urban density (Nairobi corridors have higher reporting density than rural areas); outputs are **descriptive associations and triage signals**, not causal proof or structural failure predictions.

---

## H. Flask Backend, REST APIs, Auth & Security

- **App Factory (`backend/app/__init__.py`):** Registers 7 blueprints (`auth`, `users`, `reports`, `assets`, `reviews`, `analytics`, `admin`), applies `ProxyFix` in production, configures same-origin CORS, enforces `MAX_CONTENT_LENGTH = 16 MB` with JSON `413` handler, exposes `/health` (liveness) and `/ready` (readiness verifying SavedModel + MongoDB), and serves `frontend/`.
- **Authentication (`backend/app/routes/auth.py`, `backend/app/utils/auth_helpers.py`):**
  - Passwords hashed with Werkzeug (`scrypt` / `pbkdf2:sha256`, salted per user); strong password complexity enforced on registration/change.
  - Signed HS256 JWT tokens (`create_access_token`) with 24-hour expiry; `get_current_user()` resolves the live MongoDB user by `_id`.
  - **2FA Email OTP:** Mandatory for all email/password logins and all privileged (`engineer`, `admin`) accounts (even via Google Sign-In); 6-digit cryptographically random OTP, 5-minute expiry, 60-second resend cooldown, max 5 attempts, max 5 sends/hour, single-use invalidation, **zero production OTP bypass** (`ProductionConfig.ENABLE_DEMO_OTP = False`).
  - **Google Identity Services:** Verified server-side via Google's `tokeninfo` endpoint (audience, issuer, expiry, `email_verified`); new Google accounts default strictly to `citizen`.
  - **Invitation Security (`backend/app/routes/reviews.py`):** 32-byte URL-safe `secrets.token_urlsafe(32)` tokens, 7-day expiry, strict recipient identity enforcement (`403` on wrong account), single-use acceptance (`409` on repeat), no silent auto-acceptance on link open, and preserved Lead Engineer ownership.

---

## I. MongoDB & Data Persistence

Core collections in `civil_infrastructure` (`backend/app/services/database.py`):
- `users` (unique index on `email`, role, EBK registration, `verification_status`, 2FA state)
- `infrastructure_assets` (asset type, location, coordinates)
- `infrastructure_reports` (indexed on `user_id` and `date_submitted`; stores canonical `status`: `Received → Verified → Under Review → Resolved`, plus `metadata` containing RVSI, `inspection_notebook`, `inspection_progress`, `collaborators[]`, `physical_engineering_assessment`, `professional_closure`, `resolved_at`, and `status_history[]`)
- `submitted_images` (linked via `report_id`; stores filename, dimensions)
- `ai_assessments` (linked via `image_id`; immutable V2.1 model outputs)
- `professional_reviews` (linked via `assessment_id` and `reviewer_id`; Engineer confirm/override records)
- `citizen_notifications`, `safety_advisories`, `weather_cache`, `system_state`

---

## J. Frontend, Geographic Monitoring & Seven-Day Policy

- **Frontend (`frontend/`):** Vanilla HTML5/CSS3/ES6+ SPA without heavy build bundlers. `api.js` resolves same-origin `'/api'` in production (with environment-aware error handling and non-JSON gateway fallback); `submission.js` validates total upload size (15.5 MB effective budget within 16 MB Flask limit) and sends each photo once under `'images'`; `dashboard.js` renders KPIs (including the **My Lead Cases** / **Cases Shared With Me** toggle), charts, and Monitoring Intelligence; `review.js` manages the Inspection Notebook, N/A audit justifications, FHWA measurements, collaboration, and professional closure; `components.css` provides scoped mobile responsiveness (`<= 768px`, `<= 430px`) for `#view-review`.
- **Geographic Monitoring (`frontend/js/map.js`, `backend/app/routes/reports.py:975-1115`):**
  - Leaflet + OpenStreetMap tiles, marker clustering, zoom-attenuated heatmap layer, active Safety Advisories, and a **4-quarter `conic-gradient` Under Review progress circle** driven directly by persisted `calculate_inspection_progress()` (`quarters` 0–4).
  - **7-Day Resolved-Report Policy:** Resolved reports whose `resolved_at` is older than 7 days are automatically omitted from the default operational map view (`reports.py:984-996`), while remaining permanently preserved in MongoDB and accessible when explicitly filtering `status=Resolved` or in historical analytics.

---

## K. Docker, Containerization & Cloud CI/CD

- **`Dockerfile`:** `python:3.11-slim`, installs `libgl1`, `libglib2.0-0`, `curl`, `requirements.txt` (including TensorFlow CPU, PyMongo, Flask, Gunicorn, `azure-communication-email`, `azure-storage-blob`), copies `backend/`, `frontend/`, `wsgi.py`, exposes `8080`, configures `HEALTHCHECK` against `/ready`, and launches `gunicorn --bind 0.0.0.0:${PORT} --workers 1 --threads 4 --timeout 300 wsgi:app`.
- **Active Production Cloud Deployment — Azure Container Apps (`.github/workflows/deploy-azure.yml`):**
  1. `regression-tests` job runs `python -m unittest discover -s tests -v` against a live `mongo:7` service container.
  2. Verifies all four V2.1 SavedModel SHA-256 checksums.
  3. Builds `linux/amd64` Docker image, runs live container smoke tests (`/ready`, `/health`, `/api/health`, `/api/reports/public/recent`, `/`), and verifies no `.env` secrets are baked into the image.
  4. Authenticates via Azure OIDC, pushes immutable `sha-<GITHUB_SHA>` image to **Azure Container Registry (ACR)**, and runs `backend/scripts/prepare_aca_update.py` to update **Azure Container Apps** atomically while preserving managed identity, secrets, and ACS Email settings.
- **Historical Alternative in Repo (`cloudbuild.yaml`, `deploy_cloud_run.sh`):** Early prototype deployment scripts for Google Cloud Run remain in the repository for reference; active production runs on **Azure Container Apps + ACR + MongoDB Atlas + Azure Blob Storage + ACS Email**.

---

## L. End-to-End Lifecycle Walkthroughs

1. **Citizen Report → AI → RVSI → Persistence:** `submission.js:processAiSubmission` → `POST /api/reports` → `save_uploaded_image` (Azure Blob / local) → `inference_service.detect_defects` (`0.30` conf, `0.50` class-aware NMS) → `severity_service.calculate_rvsi` → `validation_service.validate_report` → inserts `infrastructure_reports` (`status='Received'`), `submitted_images`, `ai_assessments`.
2. **Engineer Verification → Collaboration → Notebook → Map:** `POST /api/reviews/<assessment_id>` or `/report/<id>` sets `Verified` + assigns Lead Engineer → `POST /api/reviews/report/<id>/collaborators` creates 7-day `invitation_token` + dispatches ACS email + in-app notification → invited Engineer opens `/?invite_token=...` (redirects through login + 2FA preserving `pendingInviteToken`) → explicitly clicks **Accept Invitation** (`POST /api/reviews/invitations/<token>/respond`) → case appears under **Cases Shared With Me** → Engineers complete objectives (or mark N/A with mandatory justification & audit history) via `POST /api/reviews/report/<id>/inspection-notebook` → `calculate_inspection_progress` updates `quarters` (1–4) → Infrastructure Map progress circle updates automatically → Lead Engineer records FHWA measurements (`POST /api/reviews/report/<id>/measurements`) and resolves case (`status='Resolved'`, `resolved_at` set, Citizen notified).
3. **No-Detection / Unsuitable Evidence Closure:** Zero-detection report submits cleanly (`None Detected`, RVSI `0.0`, `Low`, `Received`) → Engineer inspects photo → closes via `POST /api/reviews/report/<id>/professional-closure` with documented outcome (`no_visible_defect`, `unsuitable_image`, or `duplicate_or_invalid`) and reason → transitions to `Resolved` while preserving original AI telemetry and obeying the 7-day operational map retention window.

---

## M. Defense Preparation — 20 Likely Technical Questions & Model Answers

1. **Why did you choose SSD-MobileNetV2 over Faster R-CNN or YOLOv8?**  
   SSD-MobileNetV2 is a lightweight single-stage detector optimized for CPU inference in resource-constrained cloud containers, avoiding GPU hosting costs while maintaining real-time response latency (~0.3–1s per image).
2. **Why is your confidence threshold `0.30` and NMS IoU `0.50`?**  
   `0.30` prioritizes high recall for safety-critical road defect screening so genuine defects are not missed before Engineer review, while class-aware hard NMS at IoU `0.50` removes duplicate overlapping predictions of the same defect class without suppressing co-located multi-class distress.
3. **Why does InfraVision use class-aware NMS instead of class-agnostic NMS?**  
   Real road distress frequently exhibits co-located defects (e.g., alligator cracking surrounding a pothole). Class-agnostic NMS would discard the secondary defect class; class-aware NMS preserves both for professional engineering inspection.
4. **Why is model confidence excluded from the RVSI formula?**  
   Confidence measures neural network certainty, not physical distress severity. A faint or shadowed severe pothole may have moderate confidence, while a small crisp crack may have high confidence. RVSI strictly measures visual geometry (union area, spatial span, multiplicity).
5. **How do you avoid double-counting overlapping bounding boxes in RVSI?**  
   `SeverityService.calculate_boxes_union_area()` implements a 2D sweep-line algorithm (Klee's measure) that computes the exact geometric union of normalized boxes clamped to `[0, 1]`.
6. **Can InfraVision measure pothole depth from a single smartphone photograph?**  
   No. Monocular 2D RGB images lack calibrated depth information. InfraVision explicitly separates image-derived RVSI screening from physical FHWA LTPP depth/width measurements entered on-site by verified civil engineers.
7. **Which published standard backs your physical engineering assessment?**  
   The FHWA Long-Term Pavement Performance (LTPP) Distress Identification Manual: pothole depth (`<25mm` Low, `25–50mm` Moderate, `>50mm` High) and Longitudinal/Transverse/Block crack mean width (`<=6mm` Low, `>6–19mm` Moderate, `>19mm` High). Generic surface deterioration intentionally has no fabricated numeric FHWA formula.
8. **Is your Monitoring Intelligence module a Generative RAG system?**  
   No. It is a deterministic, retrieval-grounded analytics and rule-based decision-support engine combining MongoDB aggregations, Open-Meteo precipitation retrieval, and curated KeNHA/KURA/KMD/NCA engineering knowledge. It does not use an LLM and explicitly avoids hallucination or causal claims.
9. **How do you prevent unverified citizens or impostors from accessing Engineer tools?**  
   `@role_required('engineer', 'admin')` validates the signed JWT, queries the live user document by `_id`, enforces role membership, and requires `verification_status == 'verified'` (granted only by an Administrator after EBK registration validation).
10. **How does your 2FA OTP implementation protect against brute-force and replay attacks?**  
    Cryptographically random 6-digit OTPs expire in 5 minutes, are invalidated immediately upon single use, enforce a 60-second resend cooldown, cap hourly sends at 5, lock out after 5 failed attempts, and disable all demo fallbacks in `ProductionConfig`.
11. **What happens if a citizen uploads a photo with no detections above `0.30`?**  
    The report is still saved with `None Detected`, `RVSI = 0.0`, `Low` severity, and `Received` status so it appears at the top of the Engineer `Awaiting Review` queue. Zero detections is never treated as proof that the road is defect-free; Engineers can override the class/severity or apply a documented professional closure.
12. **How are Engineer collaboration invitations secured?**  
    Each invite generates a 32-byte random `invitation_token` with 7-day expiry, sends a link via ACS Email without Citizen PII, requires authenticated login matching the invited Engineer's `user_id` (`403` otherwise), blocks silent auto-acceptance, prevents duplicate acceptance (`409`), and preserves Lead Engineer ownership.
13. **How do you prevent concurrent edits in the Inspection Notebook from overwriting another Engineer's work?**  
    Optimistic concurrency control via `expected_updated_at`: if `notebook.last_updated_at` has changed since the Engineer loaded the case, the backend returns HTTP `409 Conflict` and prompts a refresh.
14. **How does the Infrastructure Map stay synchronized with Inspection Notebook progress?**  
    `GET /api/reports/map` computes 4-phase progress (`calculate_inspection_progress`) directly from the persisted MongoDB checklist for `Under Review` reports, and `map.js` renders a 4-quarter `conic-gradient` progress indicator refreshed automatically upon notebook save.
15. **What happens to resolved reports after 7 days?**  
    They are automatically filtered out of the default active Infrastructure Map (`reports.py:984-996`) to reduce visual clutter, while remaining permanently stored in MongoDB and accessible via `status=Resolved` or historical analytics.
16. **How is Citizen privacy protected on the public Infrastructure Map?**  
    `GET /api/reports/map` omits Citizen names, emails, user IDs, and private Engineer notes, exposing only location, asset type, AI preliminary telemetry, and public-safe professional assessment status.
17. **Why does Gunicorn run 1 worker with 4 threads in Docker?**  
    Each Gunicorn worker loads its own TensorFlow SavedModel into RAM. One worker avoids duplicating model memory inside the container while 4 threads handle concurrent HTTP/database I/O.
18. **How do you guarantee the deployed container runs the exact verified V2.1 model?**  
    GitHub Actions (`deploy-azure.yml`) verifies all four SavedModel SHA-256 checksums before building the Docker image and again inside the built container during smoke testing.
19. **What are the main limitations of your current system?**  
    Bounding-box precision on complex field scenes is lower than image-level classification accuracy due to class imbalance and varied lighting; RVSI is a 2D visual heuristic rather than a 3D structural metric; Monitoring Intelligence is descriptive rather than predictive; and no offline mobile PWA caching is implemented yet.
20. **Key files to open during a live defense demonstration:**
    - `backend/app/services/inference.py` (V2.1 SavedModel + `0.30` threshold + `0.50` class-aware NMS)
    - `backend/app/services/severity.py` (RVSI sweep-line union + FHWA LTPP depth/width rules)
    - `backend/app/routes/reviews.py` (RBAC, collaboration tokens, N/A audit history, 4-phase progress, professional closure)
    - `backend/app/services/monitoring_intelligence.py` (Retrieval-grounded analytics engine)
    - `.github/workflows/deploy-azure.yml` & `Dockerfile` (CI/CD + SHA-256 verification)
