#!/bin/bash

# Exit on any error
set -e

echo "Setting up pyfidelity development environment..."

# Function to run commands with error handling
run_command() {
    echo "Running: $*"
    if ! "$@"; then
        echo "Error running command: $*"
        exit 1
    fi
}

# Function to verify installation
verify_installation() {
    echo "Verifying installation..."
    
    # Test Python import
    if python -c "import pyfidelity; print('✓ Pyfidelity import successful')" 2>/dev/null; then
        echo "✓ Pyfidelity import successful"
    else
        echo "⚠ Pyfidelity import failed - this may be expected if there are import issues"
    fi
    
    # Test pytest
    if python -m pytest --version >/dev/null 2>&1; then
        echo "✓ pytest is working"
    else
        echo "⚠ pytest test failed"
    fi
    
    echo "✓ Installation verification complete"
}

# Update system packages
sudo apt-get update

# Upgrade pip
echo "Upgrading pip..."
run_command python -m pip install --upgrade pip

# Install base dependencies
echo "Installing base dependencies..."
run_command pip install -r requirements.txt

# Install development dependencies
echo "Installing development dependencies..."
run_command pip install -r requirements-dev.txt

# Install the package in development mode
echo "Installing pyfidelity in development mode..."
run_command pip install -e .

# Install the Camoufox browser, plus the system libraries Firefox builds need
echo "Installing Camoufox..."
run_command python -m camoufox fetch
run_command python -m playwright install-deps firefox

# Verify installation
verify_installation

echo ""
echo "Development environment setup complete!"
echo ""
echo "Available commands:"
echo "  python run_integration_tests.py           # Run integration tests"
echo ""
echo "Desktop environment available at: http://localhost:6080"
echo "Password: greenseed2025"
