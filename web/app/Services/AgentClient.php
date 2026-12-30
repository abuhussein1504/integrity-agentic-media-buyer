<?php

namespace App\Services;

use App\Exceptions\AgentException;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\Client\PendingRequest;
use Illuminate\Http\Client\Response;
use Illuminate\Support\Facades\Http;

class AgentClient
{
    public function get(string $path, array $query = []): array
    {
        return $this->send(fn (PendingRequest $http) => $http->get($path, $query))->json();
    }

    public function post(string $path, array $data): array
    {
        return $this->send(fn (PendingRequest $http) => $http->post($path, $data))->json();
    }

    public function delete(string $path): void
    {
        $this->send(fn (PendingRequest $http) => $http->delete($path));
    }

    public function download(string $id): Response
    {
        return $this->send(fn (PendingRequest $http) => $http->get("files/{$id}/download"));
    }

    private function send(callable $call): Response
    {
        $headers = array_filter([config('agent.auth_header') => config('agent.auth_value')]);
        $http = Http::baseUrl(config('agent.url'))->withHeaders($headers)->acceptJson()->timeout(120);

        try {
            $response = $call($http);
        } catch (ConnectionException $e) {
            throw new AgentException('Cannot reach the agent API (or it timed out): '.$e->getMessage());
        }

        if ($response->failed()) {
            throw new AgentException("API error {$response->status()}: ".mb_substr($response->body(), 0, 500));
        }

        return $response;
    }
}