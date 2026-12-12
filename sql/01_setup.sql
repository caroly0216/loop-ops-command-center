-- 01_setup.sql
-- Creates the database and schemas for the Loop BizOps challenge.

-- Step 1: Run once while connected to the "postgres" database.
-- if loop_challenge already exists, skip this line.
CREATE DATABASE loop_challenge;

-- Step 2: Switch the connection to "loop_challenge", then run:
CREATE SCHEMA IF NOT EXISTS raw;      -- CSV loaded as-is
CREATE SCHEMA IF NOT EXISTS staging;  -- typed and cleaned data
CREATE SCHEMA IF NOT EXISTS mart;     -- star schema for analysis

-- Verify schemas
SELECT schema_name
FROM information_schema.schemata
WHERE schema_name IN ('raw', 'staging', 'mart');