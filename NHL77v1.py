// Fix for the left bar soccer display
// This modifies the displayStats function to check actual games scheduled for today/tomorrow

function displayStats(issues) {
    const sportCounts = {};
    issues.forEach(issue => {
        sportCounts[issue.sport] = (sportCounts[issue.sport] || 0) + 1;
    });
    
    // Get today and tomorrow dates using the existing function
    const today_str = new Date().toISOString().split('T')[0];
    const tomorrow = (new Date(new Date().setDate(new Date().getDate() + 1))).toISOString().split('T')[0];
    
    // Check actual games scheduled for today and tomorrow
    // (This would need to check the actual games database)
    // For now, we'll use a placeholder check
    const games_today = checkGamesScheduledToday(today_str);
    const games_tomorrow = checkGamesScheduledTomorrow(tomorrow);
    
    let display_html = '<div class="stats">';
    html += `<div class="stat-card"><div class="stat-value">${issues.length}</div><div class="stat-label">Total Issues</div></div>`;
    
    for (const [sport, count] of Object.entries(sportCounts)) {
        // Check if we should show "Today" or "Tomorrow" badge
        let badge_html = '';
        if (games_today[sport]) {
            badge_html = `<span class="today-badge">Today · ${games_today[sport]}</span>`;
        } else if (games_tomorrow[sport]) {
            badge_html = `<span class="tomorrow-badge">Tomorrow · ${games_tomorrow[sport]}</span>`;
        } else if (count > 0) {
            // No games scheduled, just show the count
            badge_html = `<div class="stat-value">${count}</div><div class="stat-label">${sport}</div>`;
        }
        
        html += `<div class="stat-card"><div class="stat-value">${count}</div><div class="stat-label">${sport}</div>${badge_html}</div>`;
    }
    html += '</div>';
    document.getElementById('statsContainer').innerHTML = html;
    document.getElementById('statsContainer').style.display = 'block';
}

// Check games scheduled for today and tomorrow using the database
function getGamesScheduledTodayTomorrow() {
    // Make AJAX call to check games scheduled for today/tomorrow
    // The server-side code _soccer_get_today_tomorrow_counts returns this data
    // For now, we'll check if there's a global variable passed from Flask
    return window._soccer_today_tomorrow_counts || {today: {}, tomorrow: {}};
}

function checkGamesScheduledToday(date) {
    const counts = getGamesScheduledTodayTomorrow();
    return counts.today || {};
}

function checkGamesScheduledTomorrow(date) {
    const counts = getGamesScheduledTodayTomorrow();
    return counts.tomorrow || {};
}
