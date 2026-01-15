#!/bin/bash

# Script to set up local Dapr development environment with daprd placement service

set -e  # Exit on any error

echo "Setting up Dapr development environment..."

# Check if Dapr CLI is installed
if ! command -v dapr &> /dev/null; then
    echo "Dapr CLI not found. Installing Dapr CLI..."

    # Install Dapr CLI based on OS
    if [[ "$OSTYPE" == "linux-gnu"* ]]; then
        wget -q https://raw.githubusercontent.com/dapr/cli/master/install/install.sh -O - | /bin/bash
    elif [[ "$OSTYPE" == "darwin"* ]]; then
        brew install dapr/tap/dapr-cli
    else
        echo "Unsupported OS. Please install Dapr CLI manually from https://docs.dapr.io/getting-started/install-dapr-cli/"
        exit 1
    fi
fi

echo "Dapr CLI is installed."

# Initialize Dapr
echo "Initializing Dapr..."
dapr init

# Verify Dapr is running
echo "Verifying Dapr installation..."
dapr status -k

# Set up environment variables for local development
echo "Setting up environment variables..."
export DAPR_HTTP_PORT=3500
export DAPR_GRPC_PORT=50001

# Create a .env file with Dapr ports if it doesn't exist
if [ ! -f .env ]; then
    echo "Creating .env file with Dapr configuration..."
    cat > .env << EOF
# Dapr Configuration
DAPR_HTTP_PORT=3500
DAPR_GRPC_PORT=50001
EOF
fi

echo "Dapr development environment setup complete!"
echo "Dapr HTTP port: $DAPR_HTTP_PORT"
echo "Dapr GRPC port: $DAPR_GRPC_PORT"
echo ""
echo "To run your application with Dapr, use:"
echo "  dapr run --app-id todo-app --app-port 8000 --dapr-http-port 3500 --dapr-grpc-port 50001 uvicorn src.main:app --reload"
echo ""
echo "To start the Dapr placement service manually:"
echo "  dapr placement --datastore-name redis --datastore-key redis"
echo ""
echo "To check Dapr status:"
echo "  dapr status"
echo ""
echo "To stop Dapr:"
echo "  dapr stop --all"