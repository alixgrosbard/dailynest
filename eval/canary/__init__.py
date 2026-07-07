"""Offline canary harness for the DailyNest digest pipeline.

A synthetic family ("Maple") + a scripted email corpus with KNOWN-correct
expected output, run through the REAL pipeline (scanner classification ->
parser extraction -> DigestSender render) and diffed into a daily PASS/FAIL
number. See README.md.
"""
