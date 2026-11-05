/**
 * The single Jira boundary: every Jira read and write goes through here.
 *
 * <p>Nothing else in the system knows which Jira it is talking to. The demo
 * uses the Data Center implementation; a Jira Cloud implementation can be
 * added later behind the same interface (see "Jira Cloud" in the plan).
 */
package com.example.qademo.jira;
