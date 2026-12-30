<?php

namespace Tests\Feature;

use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class AgentPanelTest extends TestCase
{
    public function test_message_is_sent_and_reply_is_kept(): void
    {
        Http::fake(['*/chat' => Http::response(['reply' => 'Hi', 'files' => []])]);

        $this->post('/chat', ['message' => 'Hello'])->assertRedirect('/');

        $this->assertSame('Hi', session('history')[0]['agent']);
    }

    public function test_empty_message_is_rejected(): void
    {
        Http::fake();

        $this->post('/chat', ['message' => ''])->assertSessionHasErrors('message');

        Http::assertNothingSent();
    }
}
