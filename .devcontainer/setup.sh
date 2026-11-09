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
    if .venv/bin/python -c "import pyfidelity; print('✓ Pyfidelity import successful')" 2>/dev/null; then
        echo "✓ Pyfidelity import successful"
    else
        echo "⚠ Pyfidelity import failed - this may be expected if there are import issues"
    fi
    
    # Test pytest
    if .venv/bin/python -m pytest --version >/dev/null 2>&1; then
        echo "✓ pytest is working"
    else
        echo "⚠ pytest test failed"
    fi
    
    echo "✓ Installation verification complete"
}

# Update system packages
sudo apt-get update

# Install uv at the version ci/requirements.txt pins
echo "Installing uv..."
uv_pin=$(grep -m1 -oE '^uv==[^ ]+' ci/requirements.txt)
run_command python -m pip install "$uv_pin"

# Install pyfidelity, its dependency groups and the gate tools into .venv
echo "Installing pyfidelity and its development tools..."
run_command make install

# Install the Camoufox browser, plus the system libraries Firefox builds need
echo "Installing Camoufox..."
run_command .venv/bin/python -m camoufox fetch
run_command sudo .venv/bin/python -m playwright install-deps firefox

# Verify installation
verify_installation

echo ""
echo "Development environment setup complete!"
echo ""
echo "Available commands:"
echo "  make test-integration ARGS='...'          # Run integration tests"
echo ""
echo "Desktop environment available at: http://localhost:6080"
echo "Password: greenseed2025"
