@extends('layout')
@section('content')
<h1>Chat with the agent</h1>
<div class="muted">{{ $me['full_name'] }}, {{ $me['role'] }}{{ $me['sees_all_clients'] ? ', all clients' : '' }}</div>

<div class="thread">
  @forelse ($history as $turn)
    <div class="bubble you" dir="auto">{{ $turn['you'] }}</div>
    <div class="card bubble agent" dir="auto">{!! preg_replace('~https?://[^\s<]+[^\s<.,)\]]~u', '<a href="$0" target="_blank" rel="noopener noreferrer">$0</a>', e($turn['agent'])) !!}@foreach ($turn['files'] as $f)<a class="file" href="{{ route('download', $f['id']) }}">Download {{ $f['filename'] }}</a>@endforeach
<div class="muted"><small>Answered in {{ $turn['seconds'] }} s</small></div></div>
  @empty
    <p class="muted">No messages yet. Pick an example or write your own.</p>
  @endforelse
</div>

<div class="row">
  @foreach (['Show me my clients', 'Research one of my clients', 'Make a Word report for my clients'] as $example)
    <button type="button" class="quiet" onclick="msg.value=this.textContent;msg.focus()">{{ $example }}</button>
  @endforeach
</div>

<form class="card composer" method="post" action="{{ route('send') }}" style="margin-top:12px"
      onsubmit="send.disabled=true;send.textContent='Working…'">
  @csrf
  <textarea id="msg" name="message" rows="3" dir="auto" required maxlength="4000" aria-label="Message"
    placeholder="Write a message. Enter sends, Shift+Enter adds a line."
    onkeydown="if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();if(!send.disabled)this.form.requestSubmit()}">{{ old('message') }}</textarea>
  <div class="row">
    <button type="submit" class="quiet" form="clear">Clear screen</button>
    <button id="send">Send</button>
  </div>
</form>
<form id="clear" method="post" action="{{ route('clear') }}">@csrf @method('delete')</form>
<script>window.scrollTo(0, document.body.scrollHeight)</script>
@endsection
