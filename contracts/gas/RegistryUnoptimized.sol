// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";

/// @title First version of article storage, kept only for the gas comparison
/// @notice Same checks as ProvenanceRegistry.registerArticle, but the full CID and source URL are stored
///         as strings and numeric fields use full 256-bit slots.
contract RegistryUnoptimized is Pausable {
    struct Article {
        bytes32 contentHash;
        address publisher;
        uint256 publishedAt;
        uint256 status;
        string contentCID;
        string sourceUrl;
    }

    mapping(address => bool) public isPublisher;
    mapping(address => string) public publisherName;
    Article[] private _articles;
    mapping(bytes32 => uint256) private _idPlusOne;

    event ArticleRegistered(uint256 indexed articleId, address indexed publisher, bytes32 contentHash);

    error PublisherNotRegistered(address caller);
    error ArticleAlreadyExists(bytes32 contentHash);
    error InvalidHash();
    error EmptyCID();

    function registerPublisher(string calldata name) external {
        isPublisher[msg.sender] = true;
        publisherName[msg.sender] = name;
    }

    function registerArticle(bytes32 contentHash, string calldata contentCID, string calldata sourceUrl)
        external
        whenNotPaused
        returns (uint256 articleId)
    {
        if (!isPublisher[msg.sender]) revert PublisherNotRegistered(msg.sender);
        if (contentHash == bytes32(0)) revert InvalidHash();
        if (bytes(contentCID).length == 0) revert EmptyCID();
        if (_idPlusOne[contentHash] != 0) revert ArticleAlreadyExists(contentHash);
        articleId = _articles.length;
        _articles.push(Article(contentHash, msg.sender, block.timestamp, 1, contentCID, sourceUrl));
        _idPlusOne[contentHash] = articleId + 1;
        emit ArticleRegistered(articleId, msg.sender, contentHash);
    }
}
