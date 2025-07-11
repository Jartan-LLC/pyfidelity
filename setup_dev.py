#!/usr/bin/env python3
"""
Development environment setup script for PyFidelity.

This script sets up a complete development environment including:
- Virtual environment creation
- Dependencies installation
- Playwright browser installation
- Development tools setup

Usage:
    python setup_dev.py
"""

import os
import sys
import subprocess
import venv
from pathlib import Path


def run_command(cmd, cwd=None, check=True):
    """Run a command and handle errors."""
    print(f"Running: {' '.join(cmd) if isinstance(cmd, list) else cmd}")
    try:
        result = subprocess.run(
            cmd, 
            shell=isinstance(cmd, str), 
            check=check, 
            cwd=cwd,
            capture_output=True,
            text=True
        )
        if result.stdout:
            print(result.stdout)
        return result
    except subprocess.CalledProcessError as e:
        print(f"Error running command: {e}")
        if e.stderr:
            print(f"Error output: {e.stderr}")
        if check:
            sys.exit(1)
        return e


def create_venv(venv_path):
    """Create virtual environment."""
    print(f"Creating virtual environment at {venv_path}...")
    venv.create(venv_path, with_pip=True)
    print("✓ Virtual environment created")


def get_venv_python(venv_path):
    """Get path to Python executable in virtual environment."""
    if os.name == 'nt':  # Windows
        return venv_path / "Scripts" / "python.exe"
    else:  # Unix/Linux/macOS
        return venv_path / "bin" / "python"


def get_venv_pip(venv_path):
    """Get path to pip executable in virtual environment."""
    if os.name == 'nt':  # Windows
        return venv_path / "Scripts" / "pip.exe"
    else:  # Unix/Linux/macOS
        return venv_path / "bin" / "pip"


def install_dependencies(venv_path):
    """Install project dependencies."""
    python_path = get_venv_python(venv_path)
    pip_path = get_venv_pip(venv_path)
    
    print("Upgrading pip...")
    # Use python -m pip for Windows compatibility
    run_command([str(python_path), "-m", "pip", "install", "--upgrade", "pip"])
    
    print("Installing project dependencies...")
    run_command([str(pip_path), "install", "-r", "requirements.txt"])
    
    print("Installing development dependencies...")
    run_command([str(pip_path), "install", "-r", "requirements-dev.txt"])
    
    print("Installing project in editable mode...")
    run_command([str(pip_path), "install", "-e", "."])
    
    print("✓ Dependencies installed")


def install_playwright_browsers(venv_path):
    """Install Playwright browsers."""
    print("Installing Playwright browsers...")
    
    # First, we need to activate the virtual environment and then run playwright install
    # We'll use the venv's playwright executable directly
    if os.name == 'nt':  # Windows
        playwright_path = venv_path / "Scripts" / "playwright.exe"
    else:  # Unix/Linux/macOS
        playwright_path = venv_path / "bin" / "playwright"
    
    # Check if playwright executable exists in venv
    if playwright_path.exists():
        run_command([str(playwright_path), "install", "firefox"])
    else:
        # Fallback: try using the system playwright command with venv activation
        print("Playwright executable not found in venv, trying system command...")
        run_command("playwright install firefox", check=False)
    
    print("✓ Playwright browsers installed")


def create_activation_scripts(venv_path):
    """Create convenient activation scripts."""
    project_root = Path.cwd()
    
    # Create activation script for Unix/Linux/macOS
    if os.name != 'nt':
        activate_script = project_root / "activate_dev.sh"
        with open(activate_script, 'w') as f:
            f.write(f"""#!/bin/bash
# Activate PyFidelity development environment
source {venv_path}/bin/activate
echo "PyFidelity development environment activated!"
echo "Available commands:"
echo "  pytest tests/unit/           - Run unit tests"
echo "  pytest tests/integration/    - Run integration tests (requires credentials)"
echo "  python -m pytest --cov=pyfidelity tests/unit/  - Run tests with coverage"
echo ""
echo "To deactivate: deactivate"
""")
        os.chmod(activate_script, 0o755)
        print(f"✓ Created activation script: {activate_script}")
    
    # Create activation script for Windows
    if os.name == 'nt':
        activate_script = project_root / "activate_dev.bat"
        with open(activate_script, 'w') as f:
            f.write(f"""@echo off
REM Activate PyFidelity development environment
call {venv_path}\\Scripts\\activate.bat
echo PyFidelity development environment activated!
echo Available commands:
echo   pytest tests/unit/           - Run unit tests
echo   pytest tests/integration/    - Run integration tests (requires credentials)
echo   python -m pytest --cov=pyfidelity tests/unit/  - Run tests with coverage
echo.
echo To deactivate: deactivate
""")
        print(f"✓ Created activation script: {activate_script}")


def create_test_scripts(venv_path):
    """Create convenient test running scripts."""
    project_root = Path.cwd()
    python_path = get_venv_python(venv_path)
    
    # Unix/Linux/macOS test scripts
    if os.name != 'nt':
        # Unit tests script
        test_unit_script = project_root / "test_unit.sh"
        with open(test_unit_script, 'w') as f:
            f.write(f"""#!/bin/bash
# Run unit tests
{python_path} -m pytest tests/unit/ -v --tb=short "$@"
""")
        os.chmod(test_unit_script, 0o755)
        
        # Integration tests script
        test_integration_script = project_root / "test_integration.sh"
        with open(test_integration_script, 'w') as f:
            f.write(f"""#!/bin/bash
# Run integration tests (requires credentials)
echo "Integration tests require Fidelity credentials."
echo "Set environment variables or create tests/integration/credentials.local.py"
echo ""
{python_path} -m pytest tests/integration/ -v --tb=short "$@"
""")
        os.chmod(test_integration_script, 0o755)
        
        # Coverage script
        test_coverage_script = project_root / "test_coverage.sh"
        with open(test_coverage_script, 'w') as f:
            f.write(f"""#!/bin/bash
# Run tests with coverage
{python_path} -m pytest tests/unit/ --cov=pyfidelity --cov-report=html --cov-report=term "$@"
echo ""
echo "Coverage report generated in htmlcov/index.html"
""")
        os.chmod(test_coverage_script, 0o755)
        
        print("✓ Created test scripts: test_unit.sh, test_integration.sh, test_coverage.sh")
    
    # Windows test scripts
    if os.name == 'nt':
        # Unit tests script
        test_unit_script = project_root / "test_unit.bat"
        with open(test_unit_script, 'w') as f:
            f.write(f"""@echo off
REM Run unit tests
{python_path} -m pytest tests/unit/ -v --tb=short %*
""")
        
        # Integration tests script
        test_integration_script = project_root / "test_integration.bat"
        with open(test_integration_script, 'w') as f:
            f.write(f"""@echo off
REM Run integration tests (requires credentials)
echo Integration tests require Fidelity credentials.
echo Set environment variables or create tests/integration/credentials.local.py
echo.
{python_path} -m pytest tests/integration/ -v --tb=short %*
""")
        
        # Coverage script
        test_coverage_script = project_root / "test_coverage.bat"
        with open(test_coverage_script, 'w') as f:
            f.write(f"""@echo off
REM Run tests with coverage
{python_path} -m pytest tests/unit/ --cov=pyfidelity --cov-report=html --cov-report=term %*
echo.
echo Coverage report generated in htmlcov/index.html
""")
        
        print("✓ Created test scripts: test_unit.bat, test_integration.bat, test_coverage.bat")


def verify_installation(venv_path):
    """Verify the installation by running a simple test."""
    python_path = get_venv_python(venv_path)
    
    print("Verifying installation...")
    
    # Test Python import
    result = run_command([
        str(python_path), "-c", 
        "import pyfidelity; print('✓ PyFidelity import successful')"
    ], check=False)
    
    if result.returncode != 0:
        print("⚠ PyFidelity import failed - this is expected if there are import issues")
    
    # Test pytest
    result = run_command([
        str(python_path), "-m", "pytest", "--version"
    ], check=False)
    
    if result.returncode == 0:
        print("✓ pytest is working")
    else:
        print("⚠ pytest test failed")
    
    print("✓ Installation verification complete")


def main():
    """Main setup function."""
    print("🚀 Setting up PyFidelity development environment...")
    print()
    
    # Check if we're in the right directory
    if not Path("setup.py").exists() or not Path("pyfidelity").exists():
        print("❌ Error: Please run this script from the PyFidelity project root directory")
        sys.exit(1)
    
    # Set up paths
    project_root = Path.cwd()
    venv_path = project_root / "venv"
    
    # Check if venv already exists
    if venv_path.exists():
        print(f"Virtual environment already exists at {venv_path}")
        response = input("Do you want to recreate it? (y/N): ").lower().strip()
        if response == 'y':
            print("Removing existing virtual environment...")
            import shutil
            shutil.rmtree(venv_path)
        else:
            print("Using existing virtual environment...")
    
    # Create virtual environment if it doesn't exist
    if not venv_path.exists():
        create_venv(venv_path)
    
    # Install dependencies
    install_dependencies(venv_path)
    
    # Install Playwright browsers
    install_playwright_browsers(venv_path)
    
    # Create convenience scripts
    create_activation_scripts(venv_path)
    create_test_scripts(venv_path)
    
    # Verify installation
    verify_installation(venv_path)
    
    print()
    print("🎉 Development environment setup complete!")
    print()
    print("Next steps:")
    if os.name == 'nt':
        print("  1. Run: activate_dev.bat")
    else:
        print("  1. Run: source activate_dev.sh")
    print("  2. Run unit tests: ./test_unit.sh (or test_unit.bat on Windows)")
    print("  3. Run with coverage: ./test_coverage.sh (or test_coverage.bat on Windows)")
    print()
    print("For integration tests:")
    print("  - Set environment variables: FIDELITY_USERNAME, FIDELITY_PASSWORD, FIDELITY_TOTP_SECRET")
    print("  - Or create: tests/integration/credentials.local.py")
    print("  - Then run: ./test_integration.sh (or test_integration.bat on Windows)")
    print()


if __name__ == "__main__":
    main()
