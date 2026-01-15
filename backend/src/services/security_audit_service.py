"""Dapr Configuration Security Audit Report

This report provides a comprehensive security audit of all Dapr component configurations,
identifying potential vulnerabilities and providing recommendations for secure configurations.
"""

import yaml
import json
from typing import Dict, List, Any, Optional
from datetime import datetime
from enum import Enum
import os
from pathlib import Path

class Severity(Enum):
    """Security issue severity levels."""

    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class SecurityIssue:
    """Represents a security issue found during the audit."""

    def __init__(self, component: str, issue_type: str, severity: Severity,
                 description: str, recommendation: str, file_path: str):
        self.component = component
        self.issue_type = issue_type
        self.severity = severity
        self.description = description
        self.recommendation = recommendation
        self.file_path = file_path
        self.timestamp = datetime.utcnow().isoformat()


class DaprSecurityAuditor:
    """Security auditor for Dapr configurations."""

    def __init__(self, components_dir: str = "backend/components"):
        self.components_dir = Path(components_dir)
        self.issues: List[SecurityIssue] = []
        self.audit_results = {
            "timestamp": datetime.utcnow().isoformat(),
            "components_audited": 0,
            "total_issues": 0,
            "critical_issues": 0,
            "high_issues": 0,
            "medium_issues": 0,
            "low_issues": 0,
            "passed_components": 0
        }

    def run_audit(self) -> Dict[str, Any]:
        """Run the complete security audit on all Dapr components."""
        print("Starting Dapr Configuration Security Audit...")

        if not self.components_dir.exists():
            print(f"Components directory does not exist: {self.components_dir}")
            return self.audit_results

        # Find all component files
        component_files = list(self.components_dir.glob("*.yaml")) + list(self.components_dir.glob("*.yml"))

        for component_file in component_files:
            self._audit_component_file(component_file)

        # Compile results
        total_component_files = len(component_files)
        self.audit_results["components_audited"] = total_component_files
        self.audit_results["total_issues"] = len(self.issues)

        for issue in self.issues:
            if issue.severity == Severity.CRITICAL:
                self.audit_results["critical_issues"] += 1
            elif issue.severity == Severity.HIGH:
                self.audit_results["high_issues"] += 1
            elif issue.severity == Severity.MEDIUM:
                self.audit_results["medium_issues"] += 1
            elif issue.severity == Severity.LOW:
                self.audit_results["low_issues"] += 1

        self.audit_results["passed_components"] = total_component_files - len([
            issue for issue in self.issues if issue.severity in [Severity.CRITICAL, Severity.HIGH]
        ])

        print(f"Audit completed. Found {len(self.issues)} issues in {total_component_files} components.")
        return self.audit_results

    def _audit_component_file(self, file_path: Path):
        """Audit a single Dapr component file."""
        try:
            with open(file_path, 'r') as f:
                content = yaml.safe_load(f)

            if not content:
                return

            # Handle both single component and list of components
            components = content if isinstance(content, list) else [content]

            for component in components:
                if component and component.get('apiVersion', '').startswith('dapr.io/'):
                    self._audit_component(component, file_path)

        except yaml.YAMLError as e:
            print(f"Error parsing YAML file {file_path}: {e}")
            self.issues.append(
                SecurityIssue(
                    component="unknown",
                    issue_type="yaml_parse_error",
                    severity=Severity.HIGH,
                    description=f"Could not parse YAML file: {e}",
                    recommendation=f"Fix the YAML syntax in {file_path}",
                    file_path=str(file_path)
                )
            )
        except Exception as e:
            print(f"Error auditing component file {file_path}: {e}")

    def _audit_component(self, component: Dict[str, Any], file_path: Path):
        """Audit a single Dapr component."""
        if not isinstance(component, dict):
            return

        component_name = component.get('metadata', {}).get('name', 'unknown')
        component_type = component.get('spec', {}).get('type', 'unknown')

        print(f"Auditing component: {component_name} (type: {component_type})")

        # Perform type-specific audits
        if 'state' in component_type:
            self._audit_state_component(component, component_name, file_path)
        elif 'pubsub' in component_type:
            self._audit_pubsub_component(component, component_name, file_path)
        elif 'secret' in component_type:
            self._audit_secret_component(component, component_name, file_path)
        elif 'bindings' in component_type:
            self._audit_binding_component(component, component_name, file_path)

        # Perform general security audits
        self._audit_general_security(component, component_name, file_path)

    def _audit_state_component(self, component: Dict[str, Any], component_name: str, file_path: Path):
        """Audit state store component configuration."""
        metadata = component.get('spec', {}).get('metadata', [])

        # Check for encryption at rest
        encryption_enabled = False
        for item in metadata:
            if item.get('name') in ['encrypt', 'enableEncryption', 'encryption'] and item.get('value') in [True, 'true', '1']:
                encryption_enabled = True
                break

        if not encryption_enabled:
            self.issues.append(
                SecurityIssue(
                    component=component_name,
                    issue_type="state_encryption_disabled",
                    severity=Severity.HIGH,
                    description=f"State store '{component_name}' does not have encryption at rest enabled",
                    recommendation="Enable encryption at rest for the state store component",
                    file_path=str(file_path)
                )
            )

        # Check for authentication
        auth_configured = False
        sensitive_keys = ['password', 'accessKey', 'apiKey', 'token', 'auth']

        for item in metadata:
            if item.get('name') in sensitive_keys:
                auth_configured = True
                # Check if value is exposed in plain text
                value = item.get('value', '')
                if isinstance(value, str) and not value.startswith('${'):  # Not a secret reference
                    self.issues.append(
                        SecurityIssue(
                            component=component_name,
                            issue_type="plain_text_secret",
                            severity=Severity.CRITICAL,
                            description=f"State store '{component_name}' contains plain text secret in {item.get('name')}",
                            recommendation="Use Dapr secret references instead of plain text values: ${{SECRET_NAME}}",
                            file_path=str(file_path)
                        )
                    )
                break

        if not auth_configured:
            self.issues.append(
                SecurityIssue(
                    component=component_name,
                    issue_type="state_auth_missing",
                    severity=Severity.HIGH,
                    description=f"State store '{component_name}' does not have authentication configured",
                    recommendation="Configure proper authentication for the state store component",
                    file_path=str(file_path)
                )
            )

    def _audit_pubsub_component(self, component: Dict[str, Any], component_name: str, file_path: Path):
        """Audit pub/sub component configuration."""
        metadata = component.get('spec', {}).get('metadata', [])

        # Check for TLS configuration
        tls_enabled = False
        for item in metadata:
            if item.get('name') in ['enableTLS', 'useTLS', 'enable_tls', 'use_tls'] and item.get('value') in [True, 'true', '1']:
                tls_enabled = True
                break

        if not tls_enabled:
            self.issues.append(
                SecurityIssue(
                    component=component_name,
                    issue_type="pubsub_tls_disabled",
                    severity=Severity.MEDIUM,
                    description=f"Pub/sub component '{component_name}' does not have TLS enabled",
                    recommendation="Enable TLS for the pub/sub component to encrypt message transmission",
                    file_path=str(file_path)
                )
            )

        # Check for authentication
        auth_configured = False
        for item in metadata:
            if item.get('name') in ['password', 'accessKey', 'apiKey', 'token', 'saslPassword', 'saslUsername', 'authToken']:
                auth_configured = True
                # Check if sensitive values are in plain text
                value = item.get('value', '')
                if isinstance(value, str) and not value.startswith('${') and len(value) > 0:
                    self.issues.append(
                        SecurityIssue(
                            component=component_name,
                            issue_type="plain_text_secret",
                            severity=Severity.CRITICAL,
                            description=f"Pub/sub component '{component_name}' contains plain text secret in {item.get('name')}",
                            recommendation="Use Dapr secret references instead of plain text values: ${{SECRET_NAME}}",
                            file_path=str(file_path)
                        )
                    )
                break

        if not auth_configured:
            self.issues.append(
                SecurityIssue(
                    component=component_name,
                    issue_type="pubsub_auth_missing",
                    severity=Severity.HIGH,
                    description=f"Pub/sub component '{component_name}' does not have authentication configured",
                    recommendation="Configure authentication for the pub/sub component",
                    file_path=str(file_path)
                )
            )

    def _audit_secret_component(self, component: Dict[str, Any], component_name: str, file_path: Path):
        """Audit secret store component configuration."""
        metadata = component.get('spec', {}).get('metadata', [])

        # Check for access control configuration
        access_control_configured = False
        for item in metadata:
            if item.get('name') in ['accessControl', 'acl', 'policy', 'allowedSecrets', 'allowedGroups']:
                access_control_configured = True
                break

        if not access_control_configured:
            self.issues.append(
                SecurityIssue(
                    component=component_name,
                    issue_type="secret_access_control_missing",
                    severity=Severity.HIGH,
                    description=f"Secret store '{component_name}' does not have access control configured",
                    recommendation="Configure access control policies for the secret store component",
                    file_path=str(file_path)
                )
            )

        # Check for audit logging
        audit_enabled = False
        for item in metadata:
            if item.get('name') in ['enableAudit', 'audit', 'logAccess'] and item.get('value') in [True, 'true', '1']:
                audit_enabled = True
                break

        if not audit_enabled:
            self.issues.append(
                SecurityIssue(
                    component=component_name,
                    issue_type="secret_audit_disabled",
                    severity=Severity.MEDIUM,
                    description=f"Secret store '{component_name}' does not have audit logging enabled",
                    recommendation="Enable audit logging for secret access in the secret store component",
                    file_path=str(file_path)
                )
            )

    def _audit_binding_component(self, component: Dict[str, Any], component_name: str, file_path: Path):
        """Audit input/output binding component configuration."""
        metadata = component.get('spec', {}).get('metadata', [])

        # Check for authentication
        auth_configured = False
        for item in metadata:
            if item.get('name') in ['password', 'accessKey', 'apiKey', 'token', 'authToken', 'authKey']:
                auth_configured = True
                # Check if sensitive values are in plain text
                value = item.get('value', '')
                if isinstance(value, str) and not value.startswith('${') and len(value) > 0:
                    self.issues.append(
                        SecurityIssue(
                            component=component_name,
                            issue_type="plain_text_secret",
                            severity=Severity.CRITICAL,
                            description=f"Binding component '{component_name}' contains plain text secret in {item.get('name')}",
                            recommendation="Use Dapr secret references instead of plain text values: ${{SECRET_NAME}}",
                            file_path=str(file_path)
                        )
                    )
                break

        if not auth_configured:
            self.issues.append(
                SecurityIssue(
                    component=component_name,
                    issue_type="binding_auth_missing",
                    severity=Severity.HIGH,
                    description=f"Binding component '{component_name}' does not have authentication configured",
                    recommendation="Configure authentication for the binding component",
                    file_path=str(file_path)
                )
            )

        # Check for TLS
        tls_enabled = False
        for item in metadata:
            if item.get('name') in ['enableTLS', 'useTLS', 'enable_tls', 'use_tls'] and item.get('value') in [True, 'true', '1']:
                tls_enabled = True
                break

        if not tls_enabled:
            self.issues.append(
                SecurityIssue(
                    component=component_name,
                    issue_type="binding_tls_disabled",
                    severity=Severity.MEDIUM,
                    description=f"Binding component '{component_name}' does not have TLS enabled",
                    recommendation="Enable TLS for the binding component to encrypt data transmission",
                    file_path=str(file_path)
                )
            )

    def _audit_general_security(self, component: Dict[str, Any], component_name: str, file_path: Path):
        """Perform general security audits on any component."""
        # Check for sensitive information in metadata
        metadata = component.get('spec', {}).get('metadata', [])

        for item in metadata:
            name = item.get('name', '').lower()
            value = item.get('value', '')

            # Check if value looks like sensitive information
            sensitive_keywords = ['password', 'secret', 'key', 'token', 'auth', 'credential']
            if any(keyword in name for keyword in sensitive_keywords):
                if isinstance(value, str) and not value.startswith('${') and len(value) > 0:
                    self.issues.append(
                        SecurityIssue(
                            component=component_name,
                            issue_type="plain_text_secret",
                            severity=Severity.CRITICAL,
                            description=f"Component '{component_name}' contains plain text secret in '{item.get('name')}'",
                            recommendation="Use Dapr secret references instead of plain text values: ${{SECRET_NAME}}",
                            file_path=str(file_path)
                        )
                    )

        # Check for proper scopes (if applicable)
        scopes = component.get('spec', {}).get('scopes', [])
        if not scopes:
            # Only warn for certain component types
            component_type = component.get('spec', {}).get('type', '')
            if any(t in component_type for t in ['pubsub', 'state', 'binding']):
                self.issues.append(
                    SecurityIssue(
                        component=component_name,
                        issue_type="missing_scopes",
                        severity=Severity.MEDIUM,
                        description=f"Component '{component_name}' does not have scopes defined, potentially allowing access from any application",
                        recommendation="Define specific scopes to limit which applications can use this component",
                        file_path=str(file_path)
                    )
                )

    def generate_report(self, output_file: Optional[str] = None) -> str:
        """Generate a security audit report."""
        report = {
            "audit_summary": self.audit_results,
            "findings": [
                {
                    "component": issue.component,
                    "issue_type": issue.issue_type,
                    "severity": issue.severity.value,
                    "description": issue.description,
                    "recommendation": issue.recommendation,
                    "file_path": issue.file_path
                } for issue in self.issues
            ],
            "severity_counts": {
                "critical": self.audit_results["critical_issues"],
                "high": self.audit_results["high_issues"],
                "medium": self.audit_results["medium_issues"],
                "low": self.audit_results["low_issues"]
            }
        }

        report_str = json.dumps(report, indent=2)

        if output_file:
            with open(output_file, 'w') as f:
                f.write(report_str)
            print(f"Security audit report saved to {output_file}")

        return report_str

    def print_summary(self):
        """Print a summary of the audit results."""
        print("\n" + "="*60)
        print("DAPR CONFIGURATION SECURITY AUDIT SUMMARY")
        print("="*60)
        print(f"Audit Timestamp: {self.audit_results['timestamp']}")
        print(f"Components Audited: {self.audit_results['components_audited']}")
        print(f"Total Issues Found: {self.audit_results['total_issues']}")
        print(f"Critical Issues: {self.audit_results['critical_issues']}")
        print(f"High Issues: {self.audit_results['high_issues']}")
        print(f"Medium Issues: {self.audit_results['medium_issues']}")
        print(f"Low Issues: {self.audit_results['low_issues']}")
        print(f"Secure Components: {self.audit_results['passed_components']}")
        print("="*60)

        if self.issues:
            print("\nTOP ISSUES:")
            # Sort by severity and show top issues
            severity_order = {Severity.CRITICAL: 0, Severity.HIGH: 1, Severity.MEDIUM: 2, Severity.LOW: 3, Severity.INFO: 4}
            sorted_issues = sorted(self.issues, key=lambda x: severity_order[x.severity])

            for i, issue in enumerate(sorted_issues[:5]):  # Top 5 issues
                print(f"\n{i+1}. [{issue.severity.value.upper()}] {issue.issue_type}")
                print(f"   Component: {issue.component}")
                print(f"   File: {issue.file_path}")
                print(f"   Description: {issue.description}")
                print(f"   Recommendation: {issue.recommendation}")
        else:
            print("\n✅ No security issues found! Your Dapr configuration looks secure.")

        print("="*60)


def main():
    """Run the Dapr security audit."""
    import argparse

    parser = argparse.ArgumentParser(description='Audit Dapr component configurations for security issues.')
    parser.add_argument('--components-dir', '-d', default='backend/components',
                       help='Directory containing Dapr component files')
    parser.add_argument('--output-file', '-o', help='Output file for the audit report')

    args = parser.parse_args()

    auditor = DaprSecurityAuditor(components_dir=args.components_dir)
    auditor.run_audit()
    auditor.print_summary()

    if args.output_file:
        auditor.generate_report(output_file=args.output_file)

    # Exit with error code if critical or high issues found
    if auditor.audit_results['critical_issues'] > 0 or auditor.audit_results['high_issues'] > 0:
        exit(1)
    else:
        exit(0)


if __name__ == "__main__":
    main()