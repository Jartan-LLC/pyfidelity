# Installation Guide

## Quick Start

### 1. Clone the Repository
```bash
git clone https://github.com/JartanFTW/pyfidelity.git
cd pyfidelity
```

### 2. Create Virtual Environment
```bash
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

### 3. Install Dependencies
```bash
pip install -r requirements.txt
```

### 4. Install Playwright Browsers
```bash
playwright install
```

### 5. Install Development Dependencies (Optional)
```bash
pip install -r requirements-dev.txt
```

### 6. Install Package in Development Mode
```bash
pip install -e .
```

## Verify Installation

```python
from fidelity_api import FidelityClient, AsyncFidelityClient
print("Installation successful!")
```

## Next Steps

1. Review the [README.md](README.md) for usage examples
2. Check [TESTING.md](TESTING.md) for testing setup
3. See [examples/](examples/) for practical usage examples
4. Read [MIGRATION_GUIDE.md](MIGRATION_GUIDE.md) if migrating from v1

## Requirements

- Python 3.8+
- Firefox browser (installed via Playwright)
- Internet connection for Fidelity website access

## Troubleshooting

### Import Errors
If you encounter import errors, ensure all dependencies are installed:
```bash
pip install -r requirements.txt
```

### Browser Issues
If you encounter browser issues, try reinstalling Playwright browsers:
```bash
playwright install
```

### Permission Issues
If you encounter permission issues, ensure you're using a virtual environment and have proper write permissions in the project directory.
