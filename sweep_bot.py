#!/usr/bin/env python3
"""
Sweep Bot - Runs price snapshots sweep periodically
Keeps betting_lines and price_snapshots tables updated
SUPPORTS ALL 13 SPORTS
"""

import os
import sys
import time
import sqlite3
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# Add project to path
sys.path.insert(0, '/Users/nimamesghali/grokbuild/pldec15')

from price_snapshots import sweep, init, enabled, SWEEP_SPORTS

# Configuration
DB_PATH = os.getenv('SPORTSRANK_DB', '/Users/nimamesghali/grokbuild/pldec15/sports_predictions_original.db')
SLEEP_SECONDS = 300  # 5 minutes (same as original _loop)

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [sweep-bot] %(levelname)s: %(message)s',
    handlers=[
        logging.FileHandler('/Users/nimamesghali/grokbuild/pldec15/sweep_bot.log'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

def main():
    logger.info(f'Sweep Bot starting...')
    logger.info(f'DB_PATH: {DB_PATH}')
    logger.info(f'Environment: PRICE_SNAPSHOTS={os.getenv("PRICE_SNAPSHOTS", "1")}')
    logger.info(f'Sweeping ALL {len(SWEEP_SPORTS)} supported sports: {", ".join(SWEEP_SPORTS)}')
    
    # Initialize the sweep system
    if not enabled():
        logger.warning('Sweep disabled via PRICE_SNAPSHOTS env var. Set to "1" to enable.')
        sys.exit(1)
    
    init(DB_PATH)
    logger.info('Sweep system initialized')
    
    # Initial sweep
    logger.info('Running initial sweep...')
    initial_count = sweep()  # sweep() takes no arguments
    logger.info(f'Initial sweep completed: {initial_count} games processed')
    
    # Continuous sweep loop
    logger.info(f'Starting periodic sweep every {SLEEP_SECONDS // 60} minutes')
    logger.info('Press Ctrl+C to stop')
    
    while True:
        try:
            n = sweep()
            if n > 0:
                logger.info(f'Sweep: {n} games processed')
            else:
                logger.debug(f'Sweep: {n} games processed (no new games)')
            time.sleep(SLEEP_SECONDS)
        except KeyboardInterrupt:
            logger.info('Sweep bot shutting down...')
            break
        except Exception as e:
            logger.error(f'Sweep error: {e}', exc_info=True)
            time.sleep(60)  # Back off on error

if __name__ == '__main__':
    main()
