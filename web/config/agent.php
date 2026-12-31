<?php

return [
    'url' => env('AGENT_API_URL', 'http://127.0.0.1:8000/api/v1'),
    // Whatever app/api/deps.py expects, e.g. Authorization + "Bearer abc".
    'auth_header' => env('AGENT_AUTH_HEADER', 'Authorization'),
    'auth_value' => env('AGENT_AUTH_VALUE'),
];
