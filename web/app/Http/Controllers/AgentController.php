<?php

namespace App\Http\Controllers;

use App\Http\Requests\SendMessageRequest;
use App\Services\AgentClient;

class AgentController extends Controller
{
    private const LISTS = [
        'clients' => ['name', 'industry', 'status'],
        'findings' => ['client_name', 'topic', 'summary', 'source_url', 'fetched_at'],
        'reports' => ['title', 'kind', 'client_names', 'created_at'],
        'schedules' => ['kind', 'run_time', 'timezone', 'clients', 'as_word', 'last_run'],
        'runs' => ['schedule_kind', 'period', 'status', 'started_at', 'finished_at', 'error'],
        'files' => ['filename', 'kind', 'size_bytes', 'created_at'],
        'activity' => ['created_at', 'action', 'target_type', 'target_id', 'details'],
    ];

    public function __construct(private AgentClient $agent) {}

    public function chat()
    {
        return view('chat', ['me' => $this->agent->get('me'), 'history' => session('history', [])]);
    }

    public function send(SendMessageRequest $request)
    {
        set_time_limit(130); // The agent can take up to a minute.
        $message = $request->validated('message');
        $started = microtime(true);
        $out = $this->agent->post('chat', ['message' => $message]);

        session()->push('history', [
            'you' => $message,
            'agent' => $out['reply'],
            'files' => $out['files'],
            'seconds' => round(microtime(true) - $started, 1),
        ]);

        return redirect()->route('chat');
    }

    public function clear()
    {
        session()->forget('history');

        return redirect()->route('chat');
    }

    public function index(string $section)
    {
        abort_unless(isset(self::LISTS[$section]), 404);

        return view('list', [
            'section' => $section,
            'columns' => self::LISTS[$section],
            'rows' => $this->agent->get($section, request()->only('q', 'days', 'kind', 'client_id')),
        ]);
    }

    public function show(string $section, string $id)
    {
        return view('detail', ['item' => $this->agent->get("{$section}/{$id}")]);
    }

    public function stop(string $id)
    {
        $this->agent->delete("schedules/{$id}");

        return redirect()->route('list', 'schedules');
    }

    public function download(string $id)
    {
        $file = $this->agent->download($id);

        return response($file->body(), 200, [
            'Content-Type' => $file->header('Content-Type'),
            'Content-Disposition' => $file->header('Content-Disposition'),
        ]);
    }
}
