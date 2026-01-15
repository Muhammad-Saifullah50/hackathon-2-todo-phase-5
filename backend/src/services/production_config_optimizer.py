"""Production-optimized Dapr component configurations.

This module provides optimized Dapr component configurations for production environments,
including performance tuning, security hardening, and reliability enhancements.
"""

import yaml
from pathlib import Path
from typing import Dict, Any, List
import logging

logger = logging.getLogger(__name__)


class ProductionDaprConfigOptimizer:
    """Optimizer for Dapr component configurations for production environments."""

    def __init__(self, components_dir: str = "backend/components"):
        self.components_dir = Path(components_dir)
        self.optimization_rules = self._get_optimization_rules()

    def _get_optimization_rules(self) -> Dict[str, Any]:
        """Get optimization rules for production configurations."""
        return {
            "state": {
                "metadata": {
                    # Performance optimizations
                    "connectionPoolSize": {"value": "10", "required": True},
                    "maxConcurrentRequests": {"value": "100", "required": True},
                    # Security hardening
                    "enableEncryption": {"value": "true", "required": True},
                    "caCert": {"value": "${DAPR_STATE_CA_CERT}", "required": True},
                    "clientCert": {"value": "${DAPR_STATE_CLIENT_CERT}", "required": True},
                    "clientKey": {"value": "${DAPR_STATE_CLIENT_KEY}", "required": True},
                    # Reliability enhancements
                    "retries": {"value": "3", "required": True},
                    "retryIntervalMilliseconds": {"value": "500", "required": True},
                    "timeout": {"value": "30s", "required": True}
                },
                "scopes": ["production-app"]  # Limit to production applications
            },
            "pubsub": {
                "metadata": {
                    # Performance optimizations
                    "consumerID": {"value": "${DAPR_PUBSUB_CONSUMER_ID}", "required": True},
                    "authRequired": {"value": "true", "required": True},
                    # Security hardening
                    "enableTLS": {"value": "true", "required": True},
                    "saslUsername": {"value": "${DAPR_PUBSUB_SASL_USERNAME}", "required": True},
                    "saslPassword": {"value": "${DAPR_PUBSUB_SASL_PASSWORD}", "required": True},
                    "saslMechanism": {"value": "PLAIN", "required": True},
                    # Reliability enhancements
                    "maxMessageBytes": {"value": "1048576", "required": True},  # 1MB
                    "maxPartitionBytes": {"value": "1048576", "required": True},  # 1MB
                    "consumeRetryInterval": {"value": "200ms", "required": True},
                    "publishRetryInterval": {"value": "500ms", "required": True},
                    "publishRetryThreshold": {"value": "3", "required": True}
                },
                "scopes": ["production-app"]
            },
            "bindings": {
                "metadata": {
                    # Security hardening
                    "disableWorkflowEvent": {"value": "false", "required": True},
                    # Reliability enhancements
                    "timeout": {"value": "30s", "required": True},
                    "maxRetries": {"value": "5", "required": True},
                    "backoffPeriod": {"value": "2s", "required": True}
                },
                "scopes": ["production-app"]
            },
            "secret": {
                "metadata": {
                    # Security hardening
                    "enableCache": {"value": "true", "required": True},
                    "cacheSize": {"value": "1000", "required": True},
                    "cacheTTLInSeconds": {"value": "300", "required": True},  # 5 minutes
                    # Access control
                    "allowedSecrets": {"value": "${DAPR_ALLOWED_SECRETS}", "required": True}
                },
                "scopes": ["production-app"]
            }
        }

    def optimize_all_components(self) -> List[str]:
        """Optimize all Dapr component files for production.

        Returns:
            List of optimized file paths
        """
        optimized_files = []

        # Find all component files
        component_files = list(self.components_dir.glob("*.yaml")) + list(self.components_dir.glob("*.yml"))

        for component_file in component_files:
            try:
                optimized_path = self.optimize_component_file(component_file)
                if optimized_path:
                    optimized_files.append(optimized_path)
                    logger.info(f"Optimized component file: {optimized_path}")
            except Exception as e:
                logger.error(f"Error optimizing component file {component_file}: {e}")

        logger.info(f"Optimization completed. {len(optimized_files)} files optimized.")
        return optimized_files

    def optimize_component_file(self, file_path: Path) -> str:
        """Optimize a single Dapr component file for production.

        Args:
            file_path: Path to the component file to optimize

        Returns:
            Path to the optimized file
        """
        with open(file_path, 'r') as f:
            content = yaml.safe_load(f)

        if not content:
            return str(file_path)

        # Handle both single component and list of components
        components = content if isinstance(content, list) else [content]

        optimized_components = []
        for component in components:
            if not component or not isinstance(component, dict):
                optimized_components.append(component)
                continue

            # Check if it's a Dapr component
            if not component.get('apiVersion', '').startswith('dapr.io/'):
                optimized_components.append(component)
                continue

            optimized_component = self._optimize_component(component)
            optimized_components.append(optimized_component)

        # Write optimized content to production-specific file
        optimized_file_path = self.components_dir / f"production-{file_path.name}"

        with open(optimized_file_path, 'w') as f:
            yaml.dump(
                optimized_components[0] if len(optimized_components) == 1 else optimized_components,
                f,
                default_flow_style=False,
                indent=2
            )

        return str(optimized_file_path)

    def _optimize_component(self, component: Dict[str, Any]) -> Dict[str, Any]:
        """Optimize a single Dapr component for production.

        Args:
            component: Dapr component configuration

        Returns:
            Optimized component configuration
        """
        # Get component type
        component_spec = component.get('spec', {})
        component_type = component_spec.get('type', '')

        # Find optimization rules for this type
        optimization_type = self._get_optimization_type(component_type)
        if optimization_type not in self.optimization_rules:
            return component  # No specific optimizations for this type

        rules = self.optimization_rules[optimization_type]

        # Apply metadata optimizations
        metadata = component_spec.get('metadata', [])
        metadata_dict = {item.get('name'): item for item in metadata}

        # Apply required optimizations
        for key, rule in rules.get('metadata', {}).items():
            if rule.get('required', False):
                if key not in metadata_dict:
                    # Add the required metadata
                    metadata.append({
                        'name': key,
                        'value': rule['value']
                    })
                else:
                    # Update existing value
                    metadata_dict[key]['value'] = rule['value']

        # Update metadata in component
        component['spec']['metadata'] = metadata

        # Apply scope restrictions
        if 'scopes' in rules:
            component['spec']['scopes'] = rules['scopes']

        # Apply type-specific optimizations
        component = self._apply_type_specific_optimizations(component, component_type)

        return component

    def _get_optimization_type(self, component_type: str) -> str:
        """Get the optimization type based on the component type.

        Args:
            component_type: Full component type (e.g., "state.redis", "pubsub.kafka")

        Returns:
            Optimization type category
        """
        if 'state' in component_type:
            return 'state'
        elif 'pubsub' in component_type:
            return 'pubsub'
        elif 'bindings' in component_type:
            return 'bindings'
        elif 'secret' in component_type:
            return 'secret'
        else:
            return 'generic'

    def _apply_type_specific_optimizations(self, component: Dict[str, Any], component_type: str) -> Dict[str, Any]:
        """Apply type-specific optimizations.

        Args:
            component: Component to optimize
            component_type: Type of the component

        Returns:
            Optimized component
        """
        if 'state.redis' in component_type:
            return self._optimize_redis_state(component)
        elif 'state.postgres' in component_type:
            return self._optimize_postgres_state(component)
        elif 'pubsub.kafka' in component_type:
            return self._optimize_kafka_pubsub(component)
        elif 'bindings.http' in component_type:
            return self._optimize_http_binding(component)
        else:
            return component

    def _optimize_redis_state(self, component: Dict[str, Any]) -> Dict[str, Any]:
        """Optimize Redis state store for production."""
        spec = component.get('spec', {})
        metadata = spec.get('metadata', [])

        # Add Redis-specific production optimizations
        optimizations = [
            {'name': 'redisHost', 'value': '${DAPR_REDIS_HOST_PROD:redis-master:6379}'},
            {'name': 'password', 'value': '${DAPR_REDIS_PASSWORD}'},
            {'name': 'enableTLS', 'value': 'true'},
            {'name': 'maxRetries', 'value': '3'},
            {'name': 'maxRetryBackoff', 'value': '4s'},
            {'name': 'dialTimeout', 'value': '5s'},
            {'name': 'readTimeout', 'value': '3s'},
            {'name': 'writeTimeout', 'value': '3s'},
            {'name': 'poolSize', 'value': '10'},
            {'name': 'minIdleConnections', 'value': '1'},
            {'name': 'connMaxIdleTime', 'value': '30s'},
            {'name': 'connMaxLifetime', 'value': '0'},
        ]

        # Apply optimizations, only adding if not already present
        existing_names = {item.get('name') for item in metadata}
        for opt in optimizations:
            if opt['name'] not in existing_names:
                metadata.append(opt)

        component['spec']['metadata'] = metadata
        return component

    def _optimize_postgres_state(self, component: Dict[str, Any]) -> Dict[str, Any]:
        """Optimize PostgreSQL state store for production."""
        spec = component.get('spec', {})
        metadata = spec.get('metadata', [])

        # Add PostgreSQL-specific production optimizations
        optimizations = [
            {'name': 'connectionString', 'value': '${DAPR_POSTGRES_CONNECTION_STRING}'},
            {'name': 'table', 'value': 'dapr_state'},
            {'name': 'schema', 'value': 'public'},
            {'name': 'actorStateStore', 'value': 'true'},
            {'name': 'caCert', 'value': '${DAPR_POSTGRES_CA_CERT}'},
            {'name': 'clientCert', 'value': '${DAPR_POSTGRES_CLIENT_CERT}'},
            {'name': 'clientKey', 'value': '${DAPR_POSTGRES_CLIENT_KEY}'},
            {'name': 'connectionMaxIdleTime', 'value': '60s'},
            {'name': 'connectionMaxLifetime', 'value': '30m'},
            {'name': 'poolMaxConns', 'value': '20'},
            {'name': 'poolMinConns', 'value': '5'},
        ]

        # Apply optimizations, only adding if not already present
        existing_names = {item.get('name') for item in metadata}
        for opt in optimizations:
            if opt['name'] not in existing_names:
                metadata.append(opt)

        component['spec']['metadata'] = metadata
        return component

    def _optimize_kafka_pubsub(self, component: Dict[str, Any]) -> Dict[str, Any]:
        """Optimize Kafka pub/sub for production."""
        spec = component.get('spec', {})
        metadata = spec.get('metadata', [])

        # Add Kafka-specific production optimizations
        optimizations = [
            {'name': 'brokers', 'value': '${DAPR_KAFKA_BROKERS}'},
            {'name': 'consumerGroup', 'value': '${DAPR_KAFKA_CONSUMER_GROUP_NAME}'},
            {'name': 'authType', 'value': 'password'},
            {'name': 'saslUsername', 'value': '${DAPR_KAFKA_SASL_USERNAME}'},
            {'name': 'saslPassword', 'value': '${DAPR_KAFKA_SASL_PASSWORD}'},
            {'name': 'saslMechanism', 'value': 'PLAIN'},
            {'name': 'version', 'value': '2.1.1'},
            {'name': 'maxMessageBytes', 'value': '1048576'},
            {'name': 'clientID', 'value': 'dapr-producer'},
            {'name': 'consumeRetryInterval', 'value': '200ms'},
            {'name': 'publishRetryInterval', 'value': '500ms'},
            {'name': 'publishRetryThreshold', 'value': '3'},
            {'name': 'disableTls', 'value': 'false'},
            {'name': 'saslHandshake', 'value': 'true'},
            {'name': 'timeout', 'value': '10s'},
        ]

        # Apply optimizations, only adding if not already present
        existing_names = {item.get('name') for item in metadata}
        for opt in optimizations:
            if opt['name'] not in existing_names:
                metadata.append(opt)

        component['spec']['metadata'] = metadata
        return component

    def _optimize_http_binding(self, component: Dict[str, Any]) -> Dict[str, Any]:
        """Optimize HTTP binding for production."""
        spec = component.get('spec', {})
        metadata = spec.get('metadata', [])

        # Add HTTP-specific production optimizations
        optimizations = [
            {'name': 'url', 'value': '${DAPR_HTTP_BINDING_URL}'},
            {'name': 'method', 'value': 'POST'},
            {'name': 'timeout', 'value': '30s'},
            {'name': 'disableWorkflowEvent', 'value': 'false'},
            {'name': 'caCert', 'value': '${DAPR_HTTP_CA_CERT}'},
            {'name': 'clientCert', 'value': '${DAPR_HTTP_CLIENT_CERT}'},
            {'name': 'clientKey', 'value': '${DAPR_HTTP_CLIENT_KEY}'},
            {'name': 'maxRetries', 'value': '5'},
            {'name': 'backoffPeriod', 'value': '2s'},
            {'name': 'contentType', 'value': 'application/json'},
        ]

        # Apply optimizations, only adding if not already present
        existing_names = {item.get('name') for item in metadata}
        for opt in optimizations:
            if opt['name'] not in existing_names:
                metadata.append(opt)

        component['spec']['metadata'] = metadata
        return component

    def generate_production_config(self, output_dir: str = "backend/components/production") -> str:
        """Generate complete production configuration from optimized components.

        Args:
            output_dir: Directory to save production configurations

        Returns:
            Path to the production configuration directory
        """
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        # Optimize all components and save to production directory
        optimized_files = self.optimize_all_components()

        # Create a summary of optimizations
        summary = {
            "timestamp": "2026-01-11T00:00:00Z",
            "optimized_files": optimized_files,
            "optimization_rules_applied": list(self.optimization_rules.keys()),
            "total_optimizations": len(optimized_files)
        }

        # Save summary
        summary_path = output_path / "optimization-summary.yaml"
        with open(summary_path, 'w') as f:
            yaml.dump(summary, f, default_flow_style=False, indent=2)

        logger.info(f"Production configuration generated at {output_path}")
        return str(output_path)

    def validate_production_readiness(self, component: Dict[str, Any]) -> List[str]:
        """Validate if a component is production-ready.

        Args:
            component: Component to validate

        Returns:
            List of issues found (empty if production-ready)
        """
        issues = []

        # Check for required production attributes
        spec = component.get('spec', {})
        metadata = spec.get('metadata', [])
        metadata_names = [item.get('name') for item in metadata]

        # Check for security configurations
        component_type = spec.get('type', '')
        optimization_type = self._get_optimization_type(component_type)

        if optimization_type in self.optimization_rules:
            required_metadata = {
                key for key, rule in self.optimization_rules[optimization_type].get('metadata', {}).items()
                if rule.get('required', False)
            }

            missing_metadata = required_metadata - set(metadata_names)
            if missing_metadata:
                issues.extend([f"Missing required metadata: {name}" for name in missing_metadata])

        # Check for scope restrictions
        if 'scopes' not in component.get('spec', {}):
            component_category = optimization_type
            if component_category in ['state', 'pubsub', 'bindings']:
                issues.append(f"Missing scopes restriction - component accessible by all applications")

        # Check for sensitive values not using secret references
        for item in metadata:
            name = item.get('name', '').lower()
            value = item.get('value', '')

            if isinstance(value, str) and any(sensitive in name for sensitive in ['password', 'secret', 'key', 'token']):
                if not value.startswith('${') and len(value) > 0:  # Not a secret reference
                    issues.append(f"Plain text secret in '{name}' - use secret reference instead")

        return issues


# Global instance for dependency injection
production_config_optimizer = ProductionDaprConfigOptimizer()


def main():
    """Generate production-optimized Dapr configurations."""
    import argparse

    parser = argparse.ArgumentParser(description='Optimize Dapr component configurations for production.')
    parser.add_argument('--components-dir', '-d', default='backend/components',
                       help='Directory containing Dapr component files')
    parser.add_argument('--output-dir', '-o', default='backend/components/production',
                       help='Directory to save production-optimized configurations')

    args = parser.parse_args()

    optimizer = ProductionDaprConfigOptimizer(components_dir=args.components_dir)
    production_path = optimizer.generate_production_config(output_dir=args.output_dir)

    print(f"Production configurations generated at: {production_path}")


if __name__ == "__main__":
    main()