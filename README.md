# TENDER AI – Tender Intelligence Platform

## Overview
TENDER AI analyses original and revised tender documents to identify changes that may affect suppliers.

## Core Features
- Original and revised tender PDF comparison
- Tender requirement extraction and validation
- Added, removed, modified and unchanged clause detection
- Deadline, EMD, turnover and eligibility change analysis
- Tender risk and predictive intelligence
- Explainable AI reports
- Supplier Digital Twin assessment
- Supplier evidence integrity and expiry management
- Supplier improvement recommendations
- User registration, email verification and password reset

## Technology Stack
- Python
- Streamlit
- SQLite
- Pandas and NumPy
- Scikit-learn
- Sentence Transformers
- PyMuPDF
- ReportLab

## Installation

Create a virtual environment:

```powershell
py -3.14 -m venv .venv314
```

Install dependencies:

```powershell
.\.venv314\Scripts\python.exe -m pip install -r requirements.txt
```

## Run the Application

```powershell
.\.venv314\Scripts\python.exe -m streamlit run app.py
```

## Email Configuration

Configure these environment variables before running:

- `TENDER_AI_SMTP_EMAIL`
- `TENDER_AI_SMTP_APP_PASSWORD`
- `TENDER_AI_BASE_URL`

Never commit credentials, authentication databases or private tender documents.

## Important Notes
- Supplier readiness scores are indicative, not official eligibility decisions.
- AI-generated findings require verification against original tender documents.
- The project is under active development.
