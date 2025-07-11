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

### 4. Install Development Dependencies (Optional)
```bash
pip install -r requirements-dev.txt
```

### 5. Install Package in Development Mode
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
- Chrome/Chromium browser (for Selenium)
- Internet connection for Fidelity website access

## Troubleshooting

### Import Errors
If you encounter import errors, ensure all dependencies are installed:
```bash
pip install -r requirements.txt
```

### Browser Issues
Make sure Chrome or Chromium is installed and accessible in your PATH.

### Permission Issues
If you encounter permission issues, ensure you're using a virtual environment and have proper write permissions in the project directory.
