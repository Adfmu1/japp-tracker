# EKS overlay

This overlay intentionally does not publish an Ingress yet. The application
uses production secure cookies, so an EKS ingress must not be enabled until a
real domain, TLS certificate issuer, and load-balancer/controller configuration
are supplied.

Add a reviewed TLS ingress overlay before exposing the application publicly.
