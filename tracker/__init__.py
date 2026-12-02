"""Royal Caribbean add-on price tracker - feasibility build.

royal_api  fetch layer (HTTP only)
snapshot   storage layer (normalize, read, write)
poll       CLI: one pull -> one snapshot
diff       CLI: two snapshots -> price changes
"""
