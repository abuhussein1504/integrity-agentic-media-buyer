<?php

namespace App\Exceptions;

use Exception;
use Illuminate\Http\Request;

class AgentException extends Exception
{
    public function render(Request $request)
    {
        return $request->isMethod('get')
            ? response()->view('error', ['message' => $this->getMessage()], 502)
            : back()->withInput()->with('error', $this->getMessage());
    }
}
